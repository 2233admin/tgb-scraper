## 1. Offline interop
- [x] 1.1 Implement receipt identity and read-only stdio entry; refuse stale or ambiguous data.
- [x] 1.2 Verify error boundaries and a nonempty fixed result using the official host; run repository regression.

Offline acceptance: upstream `dev` 01919e97295211a0c0376c81177e63ea9d2cd994, `verifyDatafeedScript` with `allowEmpty=false`, Python subprocess, synthetic AAPL 1D input. Exact OHLCV and UTC timestamps matched for both bars; `getConfig` and `getBars` passed without warnings, optional `resolveSymbol` skipped, uncached MSFT failed as expected. No live market requests, registrations or bindings. `python -B -X utf8 -m pytest -q`: 999 passed, 1 skipped, 4 subtests passed.

## 2. Reuse official providers in the opposite direction
- Invoke pinned OpenAlice feeds verbatim from the crawler CLI; keep third-party sources and license together outside Git. Check their blob IDs before execution. Validate getConfig for each and an Eastmoney getBars response using only a synthetic provider response.
