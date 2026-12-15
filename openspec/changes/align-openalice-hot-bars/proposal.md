## Why
Expose the hot crawler's native daily OHLC without fetching data or treating a close-only Parquet row as a candle.

## What Changes
A read-only Stdio JSON v1 provider for the existing Eastmoney US daily job. Record a contract tag only on qualifying future receipts. Do not upgrade legacy receipts or register a production binding.

## Capabilities
### New Capabilities
- `cached-hot-bars`: Read one evidenced symbol snapshot through OpenAlice.

## Impact
Hot capture, optional batch metadata, new Python entry; no migrations of existing data or required services.
