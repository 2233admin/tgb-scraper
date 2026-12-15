## Why
Without a publication day, exact reads currently decompress every earlier body receipt, and misses decompress every captured batch. The writer already commits the authoritative checkpoint in SQLite.

## What Changes
Persist key locators and an invalidation queue in the caller's archive. Automatically initialize or catch up on undated reads. Optionally prepare a source before sharing a read-only snapshot. Never write article content, acquire history, or fall back to a scan on a warm miss.

## Capabilities
### New Capabilities
- `archive-key-index`: Verified exact lookup without publication date.

## Impact
Installed news CLI, legacy body-cache reader, existing SQLite checkpoints and synthetic acceptance fixtures.
