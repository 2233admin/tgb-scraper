## 1. Public onboarding
- [x] 1.1 Isolate private provider credentials, transport, registration metadata and checkout dispatch.
- [x] 1.2 Add official application, return-to-entry and no-key menu paths with safe cancellation.
- [x] 1.3 Build and inspect source, sdist and wheel; verify installed CLI and full regression.

Verification: a12 export 53 files, sdist 55, wheel 38; `verify_dist.py` passed, and Gitleaks found no leaks in exported source or artifacts. Clean Python 3.15 wheel smoke passed. Installed terminal displayed official FMP registration and safely skipped entry. Both keyed providers returned validated synthetic samples with the newly entered key in offline acceptance. Checkout operator guide remained available. `python -B -X utf8 -m pytest -q`: 1096 passed, 2 skipped, 73 subtests passed. No live credentials, publication or backfill.
