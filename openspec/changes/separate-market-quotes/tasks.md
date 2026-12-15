## Implementation
- [x] Verify current-only contracts and metric units for all four markets.
- [x] Reuse atomic snapshot and restricted filter with independent market paths.
- [x] Build and test installed CLI on actual responses and reconcile screen results.

Python 3.15.2, local wheel `0.1.0a6`, SHA-256 `bf3bfde8b00ff37670434a93f7ffdaf61435b8e3608b2e02069523d6a30648da`. Installed CLI refreshed 2026-12-09 16:17–16:18 UTC and screened four independent watchlists. A/HK (two each, CNBC) `0 < pe < 30 and relvol_raw > 0.7`: 600519-CN 23.20/0.7493 and 700-HK 11.37/0.7235. US (four, CNBC+Nasdaq) `0 < pe < 30 and relvol_raw > 0.1 and last_post_pct > 0`: MSFT 24.02/0.2670, last published post +2.28146% (472.1312 vs 461.6; Dec 8 20:00 ET). No same-date post for any of the four Dec 9 regular quotes. Coinbase `relvol_raw > 1` on two pairs: BTC-USD 1.0520. Read old broad snapshot after these refreshes: 7329 rows, prior digest e682a9a65c75 unchanged. No historical acquisition. Full pytest 1040 passed, 1 skipped, 40 subtests passed.
