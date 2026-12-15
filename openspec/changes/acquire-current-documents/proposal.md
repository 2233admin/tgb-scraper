## Why
Current domestic disclosures, broker reports and policy bodies are absent from the installed CLI. Legacy historical workflows may expand a list into many requests and write originals; reading a known cached news item may replay unrelated dates.

## What Changes
Add one-shot current document selection with bounded downloads and a compact default receipt. Support date-scoped lookup on existing archive checkpoints without migrating data.

## Capabilities
### New Capabilities
- `current-document-read`: Read one current document or report why its body was not obtained.

## Impact
CLI runtime, export allowlist, optional PDF dependency, docs and synthetic tests. No history or production storage changes.
