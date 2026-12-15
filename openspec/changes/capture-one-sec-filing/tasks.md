## Implementation
- [x] Add the single filing CLI, SEC submissions/index validation and private accession package.
- [x] Exercise one real 8-K, independently read main and exhibit, record exclusions and run regression.

`python -B -X utf8 hot_crawler.py --sec-8k 1108524`: Salesforce, 2026-12-02, accession `0001108524-26-000258`. `01.txt` contains Item 2.02 and the signature (3,753 characters); `02.txt` contains EX-99.1 quarterly earnings (46,627 characters). Verified local SHA-256 for both originals, both texts and the index against the manifest. Four machine files and the complete submission bundle were listed only. No backfill. `python -B -X utf8 -m pytest -q`: 1002 passed, 1 skipped, 4 subtests passed. Shared template paths `_standards/repo-standard.md` and `_standards/kit/` were unavailable; no template-compliance claim.
