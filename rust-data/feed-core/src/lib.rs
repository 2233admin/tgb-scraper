use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, LazyLock};
use std::time::Duration;

use anyhow::{Context, Result, bail, ensure};
use arrow_array::{Int32Array, RecordBatch, StringArray};
use arrow_schema::{DataType, Field, Schema};
use chrono::{DateTime, FixedOffset, NaiveDateTime, Utc};
use parquet::arrow::ArrowWriter;
use parquet::basic::Compression;
use parquet::file::{metadata::KeyValue, properties::WriterProperties};
use regex::Regex;
use reqwest::{Url, blocking::Client};
use serde::Deserialize;
use sha1::{Digest, Sha1};

#[derive(Clone, Copy)]
pub enum Format {
    Rss,
    Tencent,
}

impl Format {
    fn registry_kind(self) -> &'static str {
        match self {
            Self::Rss => "rss",
            Self::Tencent => "json_list",
        }
    }
    fn output_kind(self) -> &'static str {
        match self {
            Self::Rss => "rss",
            Self::Tencent => "json",
        }
    }
}

#[derive(Clone, Copy)]
pub struct Dataset {
    pub id: &'static str,
    pub format: Format,
}

pub struct Article {
    pub url: String,
    pub title: String,
    pub text: String,
    pub published_at: String,
}

static MARKUP: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"<[^>]+>").unwrap());

fn article(url: String, title: String, body: &str, date: Option<DateTime<Utc>>) -> Result<Article> {
    let u = Url::parse(&url).context("invalid article link")?;
    ensure!(
        matches!(u.scheme(), "http" | "https") && u.host().is_some(),
        "not an HTTP(S) article link"
    );
    ensure!(!title.trim().is_empty(), "missing article title");
    let cleaned = MARKUP.replace_all(body, " ");
    let mut text = String::with_capacity(cleaned.len().max(title.len()));
    for token in cleaned.split_whitespace() {
        if !text.is_empty() {
            text.push(' ');
        }
        text.push_str(token);
    }
    if text.is_empty() {
        text.push_str(title.trim());
    }
    Ok(Article {
        url,
        title,
        text,
        published_at: date
            .map(|ts| ts.format("%Y-%m-%d %H:%M").to_string())
            .unwrap_or_default(),
    })
}

pub fn decode(format: Format, body: &[u8]) -> Result<Vec<Article>> {
    match format {
        Format::Rss => feed_rs::parser::parse(body)
            .context("invalid RSS response")?
            .entries
            .into_iter()
            .map(|entry| {
                let link = entry
                    .links
                    .into_iter()
                    .find(|l| l.rel.as_deref().is_none_or(|rel| rel == "alternate"))
                    .context("RSS entry has no article link")?;
                let title = entry.title.context("RSS entry has no title")?.content;
                let body = entry
                    .summary
                    .as_ref()
                    .map(|s| s.content.as_str())
                    .or_else(|| entry.content.as_ref()?.body.as_deref())
                    .unwrap_or("");
                article(link.href, title, body, entry.published.or(entry.updated))
            })
            .collect(),
        Format::Tencent => {
            let reply: TencentReply =
                serde_json::from_slice(body).context("invalid Tencent JSON response")?;
            ensure!(reply.ret == 0, "Tencent returned ret={}", reply.ret);
            let first = reply
                .data
                .context("Tencent response has no data")?
                .tabs
                .into_iter()
                .next()
                .context("Tencent response has no first tab")?;
            first
                .articles
                .into_iter()
                .map(|item| {
                    let title = item
                        .title
                        .filter(|t| !t.trim().is_empty())
                        .unwrap_or_else(|| item.desc.clone());
                    article(
                        item.link.url,
                        title,
                        &item.desc,
                        item.time.map(parse_tencent_time).transpose()?.flatten(),
                    )
                })
                .collect()
        }
    }
}

#[derive(Deserialize)]
struct TencentReply {
    ret: i32,
    data: Option<Tabs>,
}
#[derive(Deserialize)]
struct Tabs {
    tabs: Vec<TencentTab>,
}
#[derive(Deserialize)]
struct TencentTab {
    #[serde(rename = "articleList")]
    articles: Vec<TencentArticle>,
}
#[derive(Deserialize)]
struct TencentArticle {
    title: Option<String>,
    #[serde(default)]
    desc: String,
    #[serde(rename = "link_info")]
    link: TencentLink,
    #[serde(rename = "publish_time")]
    time: Option<TencentTime>,
}
#[derive(Deserialize)]
struct TencentLink {
    url: String,
}
#[derive(Deserialize)]
#[serde(untagged)]
enum TencentTime {
    Text(String),
    Epoch(i64),
}

fn parse_tencent_time(time: TencentTime) -> Result<Option<DateTime<Utc>>> {
    let epoch = match time {
        TencentTime::Epoch(seconds) => seconds,
        TencentTime::Text(text) => {
            if text.is_empty() {
                return Ok(None);
            }
            if let Ok(seconds) = text.parse::<i64>() {
                seconds
            } else if let Ok(date) = DateTime::parse_from_rfc3339(&text) {
                return Ok(Some(date.to_utc()));
            } else {
                let date = NaiveDateTime::parse_from_str(&text, "%Y-%m-%d %H:%M:%S")
                    .or_else(|_| NaiveDateTime::parse_from_str(&text, "%Y-%m-%d %H:%M"))
                    .context("unsupported Tencent publish_time")?;
                return Ok(Some(
                    date.and_local_timezone(FixedOffset::east_opt(8 * 3600).unwrap())
                        .single()
                        .unwrap()
                        .to_utc(),
                ));
            }
        }
    };
    let date = if epoch >= 100_000_000_000 {
        DateTime::from_timestamp_millis(epoch)
    } else {
        DateTime::from_timestamp(epoch, 0)
    };
    Ok(Some(date.context("Tencent publish_time out of range")?))
}

#[derive(Deserialize)]
struct Registry {
    sources: Vec<Source>,
}
#[derive(Deserialize)]
struct Source {
    id: String,
    kind: String,
    config: SourceConfig,
}
#[derive(Deserialize)]
struct SourceConfig {
    #[serde(rename = "feedUrl")]
    feed_url: Option<String>,
    url: Option<String>,
    #[serde(default)]
    headers: HashMap<String, String>,
}

fn fetch(registry: &Path, dataset: Dataset) -> Result<Vec<Article>> {
    let registry: Registry =
        serde_json::from_slice(&std::fs::read(registry)?).context("invalid sources.json")?;
    let mut matches = registry
        .sources
        .into_iter()
        .filter(|entry| entry.id == dataset.id);
    let src = matches.next().context("source not in registry")?;
    ensure!(matches.next().is_none(), "source ID is duplicated");
    ensure!(
        src.kind == dataset.format.registry_kind(),
        "unexpected registry adapter kind for {}",
        dataset.id
    );
    let url = match dataset.format {
        Format::Rss => src.config.feed_url,
        Format::Tencent => src.config.url,
    }
    .context("missing source URL")?;
    let url = Url::parse(&url).context("invalid source URL")?;
    ensure!(url.scheme() == "https", "source requires HTTPS");
    let client = Client::builder().timeout(Duration::from_secs(25))
        .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36").build()?;
    let mut req = client.get(url);
    for (key, value) in src.config.headers {
        req = req.header(key, value);
    }
    let response = req.send()?.error_for_status()?;
    decode(dataset.format, &response.bytes()?)
}

fn code(url: &str) -> String {
    use std::fmt::Write;
    let digest = Sha1::digest(url.as_bytes());
    let mut id = String::with_capacity(12);
    for byte in &digest[..6] {
        write!(id, "{byte:02x}").unwrap();
    }
    id
}

pub fn write_snapshot(output: &Path, source: &str, format: Format, rows: &[Article]) -> Result<()> {
    ensure!(
        !rows.is_empty(),
        "empty response must not create a snapshot"
    );
    let names = [
        "code",
        "url",
        "board",
        "title",
        "floor",
        "uid",
        "author",
        "created_at",
        "text",
        "n_img",
        "source",
    ];
    let fields: Vec<_> = names
        .into_iter()
        .map(|name| {
            Field::new(
                name,
                if matches!(name, "floor" | "n_img") {
                    DataType::Int32
                } else {
                    DataType::Utf8
                },
                true,
            )
        })
        .collect();
    let schema = Arc::new(Schema::new(fields));
    let strings = |field: fn(&Article) -> &str| {
        Arc::new(StringArray::from_iter_values(rows.iter().map(field)))
    };
    let repeated = |value| {
        Arc::new(StringArray::from_iter_values(std::iter::repeat_n(
            value,
            rows.len(),
        )))
    };
    let batch = RecordBatch::try_new(
        Arc::clone(&schema),
        vec![
            Arc::new(StringArray::from_iter_values(
                rows.iter().map(|a| code(&a.url)),
            )),
            strings(|a| &a.url),
            repeated(source),
            strings(|a| &a.title),
            Arc::new(Int32Array::from_iter_values(std::iter::repeat_n(
                1,
                rows.len(),
            ))),
            repeated(""),
            repeated(""),
            strings(|a| &a.published_at),
            strings(|a| &a.text),
            Arc::new(Int32Array::from_iter_values(std::iter::repeat_n(
                0,
                rows.len(),
            ))),
            repeated(format.output_kind()),
        ],
    )?;
    publish_batch(
        output,
        &batch,
        KeyValue::new("captured_at_utc".into(), Utc::now().to_rfc3339()),
    )
}

/// Both feeds and series publish a closed sibling file without replacing any prior evidence.
pub fn publish_batch(output: &Path, batch: &RecordBatch, metadata: KeyValue) -> Result<()> {
    let parent = output
        .parent()
        .filter(|dir| !dir.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    std::fs::create_dir_all(parent)?;
    let mut pending = tempfile::NamedTempFile::new_in(parent)?;
    let properties = WriterProperties::builder()
        .set_compression(Compression::SNAPPY)
        .set_key_value_metadata(Some(vec![metadata]))
        .build();
    let mut writer = ArrowWriter::try_new(pending.as_file_mut(), batch.schema(), Some(properties))?;
    writer.write(batch)?;
    writer.close()?;
    pending.as_file().sync_all()?;
    pending
        .persist_noclobber(output)
        .context("cannot publish snapshot without overwriting an existing file")?;
    Ok(())
}

pub fn run_cli(datasets: &[Dataset]) -> Result<()> {
    let mut args = std::env::args_os();
    let program = args.next().unwrap_or_default();
    let (Some(id), Some(registry), Some(output), None) =
        (args.next(), args.next(), args.next(), args.next())
    else {
        bail!(
            "usage: {} SOURCE_ID SOURCES_JSON OUTPUT.parquet",
            Path::new(&program).display()
        );
    };
    let dataset = datasets
        .iter()
        .find(|d| id == d.id)
        .copied()
        .context("source does not belong to this market package")?;
    let output = Path::new(&output);
    ensure!(
        output.extension().is_some_and(|ext| ext == "parquet"),
        "output must end with .parquet"
    );
    ensure!(!output.exists(), "output already exists");
    let rows = fetch(Path::new(&registry), dataset)
        .with_context(|| format!("collecting {} via HTTP", dataset.id))?;
    if rows.is_empty() {
        println!("{} empty: no snapshot", dataset.id);
    } else {
        write_snapshot(output, dataset.id, dataset.format, &rows)?;
        println!(
            "{} fetched {} rows -> {}",
            dataset.id,
            rows.len(),
            output.display()
        );
    }
    Ok(())
}
