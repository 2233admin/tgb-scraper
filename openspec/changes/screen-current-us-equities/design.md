## Decisions
Use a single atomically replaced SQLite file per workspace. It stores the exact source bytes, their SHA-256, source and observation time alongside normalized rows. Validate before replacement. The reader trusts the locally owned snapshot and does not reparse the payload on each rule. Stdlib AST parses a closed numeric grammar compiled to parameterized SQLite predicates; SQLite NULL implements unknown comparisons. No eval, history or scheduler.

Nasdaq download: broad US-listed securities, no quote time when asOf is null, no PE or extended hours. Yahoo local import: optional first page of Most Actives, filter to USD US equities; not a live service or enrichment of Nasdaq. `relvol_raw` uses a full-day mean, not time-of-day-adjusted `relvol`. No executable prices, fill simulation or orders. OpenAlice's fixed feed contract remains unchanged.

`tgb-scraper/AGENTS.md`, `_standards/repo-standard.md` and `_standards/kit` unavailable; followed existing OpenSpec patterns without claiming template compliance.
