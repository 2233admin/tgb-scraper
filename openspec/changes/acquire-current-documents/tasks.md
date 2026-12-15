## Implementation
- [x] Integrate current announcements, report categories and policy body, without loading the private registry.
- [x] Bound local archive lookup and verify equivalent outputs on a disposable multi-day fixture.
- [x] Build from clean export, install, run four current samples, record outcome separately.

Isolated Python 3.15.2, wheel `10ee9752d038b5687d1c0293cf6b1c9000021863e263d17fe5204b3da9a80f39` built from the sdist; optional pypdf 7.3.1 installed from hash-locked wheel. Empty working directory for each installed `documents latest KIND --text` run. All four returned `full_text`, text length and SHA-256 rechecked; no working-directory files created. No historical pagination or archive writes.

| Selection | Origin ID | Scope | Characters | Requests / received bytes |
|---|---|---|---:|---:|
| CNINFO announcement | 1225717602 | 11 pages, issuer 900948; index 12-10 vs board signature 12-09 | 9323 | 2 / 193519 |
| Guosen industry | AP202612091832533824 | 7 pages, author byline and final publisher imprint | 8473 | 3 / 464408 |
| Datong strategy | 273000002084366463 | 5 pages, institution on cover; detail supplies PDF AP202612091832527622 | 2792 | 3 / 1005835 |
| Government policy | 7087837 | 7 sections, 17 clauses, HTML body only | 4264 | 2 / 306342 |

Sample time 2026-12-09 23:30 Beijing. PDF evidence concerns extractable page text, not OCR or reconstructed graphics. `test_day_lookup` exercises a disposable 9-batch database: same result, 9 replays with key only and 1 with explicit day; target corruption still fails. Not a storage reduction or a whole-archive benchmark.

Final checkout gate: `python -B -X utf8 -m pytest -q` → 1032 passed, 1 skipped, 34 subtests passed. Installed synthetic smoke passed, including equality of dated and undated readback. Source and archive Gitleaks scans reported no hits.
