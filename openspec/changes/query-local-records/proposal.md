## Why
`sources` answers where a capability comes from, not which observations already exist. News, documents, social, weather, training and market archives live in different workspaces and formats.

## What Changes
Add `data index` to project explicitly selected local files into private query snapshots. Add `data list` and `data query` to read those snapshots without an acquisition runtime, date or source tree. Publish only reader code and synthetic tests.

## Impact
Adds an offline CLI domain and per-dataset SQLite search snapshots. Does not change acquisition jobs, receipts, checkpoints, training splits or rights.