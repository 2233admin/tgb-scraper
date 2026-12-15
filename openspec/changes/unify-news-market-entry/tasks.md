## Implementation
- [x] Use the approved name for the whole product, document entry and retained external identifiers.
- [x] Separate lightweight registry access and offline reads from collector dependencies; expose news, filing and market actions.
- [x] Exercise commands on Python 3.15 with existing local evidence, compare to old results and run regression.

CPython 3.15.2, outside the checkout: 16 job definitions matched the old list exactly; `safe:11024` matched the old reader including its 670-character text and reference-only status. The stored Salesforce manifest and both text hashes matched; Eastmoney `getConfig` returned `1D`. New command boundary tests: 2 passed on 3.15.2. Default project environment, `python -B -X utf8 -m pytest -q`: 1004 passed, 1 skipped, 6 subtests passed. No backfill or remote changes.
