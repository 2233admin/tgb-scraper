## Implementation
- [x] Implement domain projections and transactional, indexed offline lookup.
- [x] Package the CLI, usage and synthetic checks without private records or indexes.
- [x] Exercise installed queries on existing data, verify limits, missing inputs and rollback, record the precise coverage.

Installed `0.1.0a8` in `nmd-local-data/.venv`; private data indexes in that workspace, not in either package. `verify_dist.py` matched source 50 / sdist 52 / wheel 35 members (wheel SHA-256 `6d75539452b31865997abd4a4f2db544846cef0f8dc9f55a15a27c981273b110`). Redacted scans: no findings. CLI smoke: missing index returns an error; after indexing and unmounting synthetic SEC sources, both stored texts still read back; unknown key gives zero records. SQLite query plan for bare key: `SEARCH records USING INDEX by_key`. Full pytest: 1,060 passed, 2 skipped, 59 subtests passed. OpenSpec strict validation passed.

Real CLI index + query + exact hit/miss on 18 datasets: markets17 42,739; domestic-documents 14,101; domestic-originals 85 (66 announcement, 1 industry, 10 strategy PDFs with extracted text, 1 PDF without a readable text layer, 4 gazette texts and 3 references); SEC filing 1 with 3,753/46,627 characters in primary/exhibit; Jin10 flash 3,434 list observations, 20 metadata-only reviewed details; weather 36,083 mentions, `寒潮` found a Gelonghui observation; CCTV 11, including `R01` rundown; Bilibili 29,425, entertainment references 91,275, social 24,444; training 4,245/270; CoinGlass 29 series/22,285 observations including revisions. A-share `index_daily_pit` 3,324, CrossMarket `10#EURUSD` 641. Yahoo-derived daily readers preserve each stored partition's versions. Existing `market screen hk` separately read a 700-HK row in its original snapshot workspace. No upstream data calls, quota or historical acquisition. No claim of complete histories, redistribution permission, or real-time updates.

Also prepared and queried the remaining local daily series. SQLite scopes: `macro_global` 18 partitions / 147,999 stored version rows, `commodities` 7 / 57,625, `usshare` 23 / 182,170. These counts include overlapping snapshot versions, not distinct trading days.

Workspace `_standards/repo-standard.md` and `_standards/kit` unavailable; followed the local OpenSpec CLI/schema and nearest change convention, no shared-template compliance claim.
