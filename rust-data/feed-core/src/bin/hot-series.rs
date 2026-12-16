use std::path::Path;

use anyhow::{Context, Result, ensure};
use arrow_array::{Array, StringArray, TimestampMicrosecondArray, UInt64Array};
use arrow_ipc::reader::StreamReader;
use arrow_schema::{DataType, TimeUnit};
use parquet::file::metadata::KeyValue;
use serde::Deserialize;

#[derive(Deserialize)]
struct Receipt {
    batch_id: String,
    observed_us: i64,
    outcome: String,
    rows: usize,
}

fn main() -> Result<()> {
    let output = std::env::args_os()
        .nth(1)
        .context("expected destination parquet path")?;
    let input = std::io::stdin();
    let mut stream = StreamReader::try_new(input.lock(), None)?;
    let batch = stream.next().context("missing Arrow batch")??;
    ensure!(
        stream.next().transpose()?.is_none(),
        "expected one receipt per file"
    );
    let schema = batch.schema();
    let key = "tgb.observation.v1";
    let raw = schema
        .metadata()
        .get(key)
        .context("missing receipt metadata")?;
    let receipt: Receipt = serde_json::from_str(raw)?;
    ensure!(receipt.rows == batch.num_rows(), "receipt length mismatch");
    ensure!(
        match receipt.outcome.as_str() {
            "captured" => receipt.rows > 0,
            "empty" | "error" => receipt.rows == 0,
            _ => false,
        },
        "invalid receipt outcome"
    );
    let ids = batch
        .column_by_name("batch_id")
        .and_then(|a| a.as_any().downcast_ref::<StringArray>())
        .context("expected batch_id")?;
    let positions = batch
        .column_by_name("ordinal")
        .and_then(|a| a.as_any().downcast_ref::<UInt64Array>())
        .context("expected ordinal")?;
    let times = batch
        .column_by_name("observed_at")
        .and_then(|a| a.as_any().downcast_ref::<TimestampMicrosecondArray>())
        .context("expected observed_at")?;
    ensure!(
        times.data_type() == &DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
        "expected UTC"
    );
    for i in 0..receipt.rows {
        ensure!(
            ids.is_valid(i)
                && ids.value(i) == receipt.batch_id
                && positions.is_valid(i)
                && positions.value(i) == i as u64
                && times.is_valid(i)
                && times.value(i) == receipt.observed_us,
            "observation identity mismatch at row {i}"
        );
    }
    feed_core::publish_batch(
        Path::new(&output),
        &batch,
        KeyValue::new(key.into(), raw.clone()),
    )
}
