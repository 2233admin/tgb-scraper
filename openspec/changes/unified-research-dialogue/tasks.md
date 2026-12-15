- [x] Integrate financial context, current publisher headline/flash, and local keyword/day search. Cashflow period + issuer follow-up covered in `test_unified_dialog.py`.
- [x] Confirm exact-day acquisition, verify readback, distinguish missing/damaged/unmatched receipts, preserve offline restriction.
- [x] Clean a16 wheel: continuous CLI replay of MSFT financial specimen, inherited quarter, real China News RSS headline with publication time and source, confirmed 65 Eastmoney rows for 2024-01-05, two distinct 301337 reasons reproduced offline. Full regression: 1149 passed, 2 skipped, 115 subtests passed. Wheel SHA-256: `b537e1e7b407a54d7231bf0f3255154898e5a908be8bda34d51ce4cb9017cb66`.

Limits: no live SEC contact used; the current 20-item wire had no eligible free mainland flash during verification. News search by period covers saved press directory metadata, not full text or a web-wide archive.
