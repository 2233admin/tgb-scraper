## Implementation
- [x] Surface the offline guide from top-level help; reuse actual setting names and bridge checks.
- [x] Point checkout and public quickstarts to the same guide; package and verify from a clean installation with no credentials or collectors.

Before: a8 installed smoke failed with `cannot discover API setup from installed help`. After: a9 installed smoke passed from a disposable workspace without inherited credentials, including blank vs set FMP key, missing external script, SEC contact presence and no value echo. Installed `config tushare` distinguished the official token from the relay key; `config jin10` in the existing local query environment showed the Windows credential target without inspecting it. README quickstart points to `news-and-market-data config`. No live provider test, backfill or publication.

`verify_dist.py`: source 51 / sdist 53 / wheel 36 files; wheel SHA-256 `63c94bb3ed17040c14bea7a77bb062c5a1e6956b993e3f3f3ebf9634c49fa755`. Both redacted Gitleaks scans reported no findings. `_standards/repo-standard.md` and `_standards/kit` unavailable: local OpenSpec schema used, no shared-template compliance claim.
