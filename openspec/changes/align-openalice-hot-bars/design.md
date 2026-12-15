## Decisions
Reuse `acquisition_cache.replay` on the original ordered OpenCLI result. The lossy Parquet projection is not a candle source. Store a versioned contract tag atomically with the receipt only for the exact existing daily/backward job invocation and selector. Treat a missing tag as unknown; never infer the adjustment from today's config. Read a single snapshot rather than stitching differently adjusted observations.

## Verification
Use synthetic, unequal OHLC values routed through the real capture path. Verify via OpenAlice `verifyDatafeedScript` at the pinned dev revision; no permanent binding, fetch or migration.
