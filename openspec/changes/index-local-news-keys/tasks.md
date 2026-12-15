## Implementation
- [x] Share verified receipt decoding with snapshot-bound lookups.
- [x] Add atomic key index build/invalidation and installed reader integration.
- [x] Exercise hits, misses, checkpoint changes, rollback and fresh-process readback; build and inspect installable artifacts.

Installed `0.1.0a4` wheel SHA-256 `7f83faaea05917bea5715d52283954974c6bdc4213080b8b38a820a095df04d7`. `verify_dist.py`: 39 source files, 41 sdist files, 24 wheel files. Isolated CPython 3.15.2 smoke passed. On separate SQLite backups of the two local archives, the cold builds decoded 29 batches for 33 SAFE keys and 6 batches for 6 VOA keys. Warm no-date lookup of `safe:8141` and `voa:4363228` decoded one batch each, missing keys decoded none, and both complete results matched dated reads. Original databases were opened read-only; no acquisition was started. `python -B -X utf8 -m pytest -q`: 1035 passed, 1 skipped, 34 subtests passed.
