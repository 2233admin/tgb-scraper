## Implementation
- [x] Add filterable release capabilities and checked inventory projection.
- [x] Inspect local prerequisites and source-bound receipts without acquisition.
- [x] Verify installed queries on captured and empty workspaces and run regressions.

Installed 0.1.0a7 wheel SHA-256 `d88f37c0752e0ff645bbeeb38f0f90a484c20fe899536fbe5c2a8c1fd485c856`; verify_dist: 45 source, 47 sdist, 30 wheel members. Installed CLI, `--workspace nmd-us-screen-live sources --type snapshot`: six capabilities, five local receipts, including Nasdaq 7,329 and four US watchlist rows; Yahoo import did not inherit Nasdaq's timestamp. Mainland news returned article and flash; research reported missing PDF extra in the base environment; crypto/options reported missing external script; crypto/research returned zero. Empty workspace HK/snapshot returned one capability, absent receipt. Global flash with registrations included Jin10 with no command. Isolated wheel smoke passed, including reverse Yahoo/Nasdaq attribution. Full regression after closing the fixture connection: 1,042 passed, 1 skipped, 40 subtests passed. No acquisition or historical backfill invoked by discovery.
