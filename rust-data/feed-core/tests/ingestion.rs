use feed_core::{Format, decode, write_snapshot};

const RSS: &[u8] = br#"<rss version="2.0"><channel><title>Feed</title><link>https://example.org/</link><description>News</description><item><title>Official release</title><link>https://example.org/a</link><pubDate>Mon, 30 Nov 2026 09:30:00 +0800</pubDate><description><![CDATA[<p>A public release</p>]]></description></item></channel></rss>"#;
const TENCENT: &[u8] = br#"{"ret":0,"data":{"tabs":[{"articleList":[{"title":"A headline","desc":"Article text","link_info":{"url":"https://example.org/a"},"publish_time":"2026-11-30 09:30:00"}]}]}}"#;

#[test]
fn tencent_array_path_is_not_a_successful_empty_list() {
    let rows = decode(Format::Tencent, TENCENT).unwrap();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].url, "https://example.org/a");
    assert!(decode(Format::Tencent, br#"{"ret":0,"data":{"tabs":{}}}"#).is_err());
    assert!(
        decode(
            Format::Tencent,
            br#"{"ret":0,"data":{"tabs":[{"articleList":[]}]}}"#
        )
        .unwrap()
        .is_empty()
    );
}

#[test]
fn rss_normalizes_article_when_writing_parquet_and_does_not_overwrite() {
    let rows = decode(Format::Rss, RSS).unwrap();
    assert_eq!(rows[0].published_at, "2026-11-30 01:30");
    assert_eq!(rows[0].text, "A public release");
    let root = tempfile::tempdir().unwrap();
    let output = root.path().join("chunk.parquet");
    write_snapshot(&output, "fixture", Format::Rss, &rows).unwrap();
    assert!(write_snapshot(&output, "fixture", Format::Rss, &rows).is_err());
    let f = std::fs::File::open(output).unwrap();
    let batch = parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder::try_new(f)
        .unwrap()
        .build()
        .unwrap()
        .next()
        .unwrap()
        .unwrap();
    assert_eq!(batch.num_rows(), 1);
    let board = batch
        .column_by_name("board")
        .unwrap()
        .as_any()
        .downcast_ref::<arrow_array::StringArray>()
        .unwrap();
    assert_eq!(board.value(0), "fixture");
    assert!(decode(Format::Rss, b"<html>Sign in</html>").is_err());
}
