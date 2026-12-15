## Implementation
- [x] Normalize bounded source snapshots with explicit provenance and missing data.
- [x] Add restricted local rule evaluation, workspace persistence and installed CLI.
- [x] Exercise boundaries, build and install, compare compound filters on one actual snapshot.

Local 0.1.0a5 wheel SHA-256 `1c1bc729c4528e00c0c2edf6bbe1924f540b9bc14d06ec81ce5d6a4020d9aaa9`. Isolated Python 3.15.2 install and CLI smoke passed. `verify_dist.py`: 42 source files, 44 sdist files, 27 wheel files. Full pytest: 1037 passed, 1 skipped, 40 subtests passed.

Nasdaq download observed 2026-12-09 16:02:01 UTC, raw SHA-256 `e682a9a65c7530d68f6854ec03a5e4bb647d4d1c16d8cbf84e8c5832a1196f7d`, 7329 distinct securities, 5794 positive market caps; no quote as-of time. Installed `market screen-us "mcap > 100b and change_pct > 3 and volume > 10m"` returned APP, CRWD, CSCO, FTNT, MSFT, PANW, PLTR, SCHW, SPCX. Raising 3 to 5 returned APP, CSCO, FTNT, SPCX. Independent Decimal comparisons over the retained raw response verified both full symbol sets. No archive replay, historical acquisition, execution or live Yahoo integration.
