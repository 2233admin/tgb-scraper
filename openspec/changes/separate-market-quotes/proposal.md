## Why
Nasdaq's broad US screen lacks valuation and relative volume; Yahoo import is not a live source. Users need a repeatable four-market latest-only screen with explicit session and currency.

## What Changes
Add a bounded, user-selectable watchlist per market to the installed CLI. Preserve broad US screening separately.

## Capabilities
### New Capabilities
- `venue-snapshots`: fetch one present quote set and screen offline, without historical candles or date traversal.

## Impact
Shared snapshot writer, market CLI, documentation, release allowlist. No changes to history jobs or upstream protocols.
