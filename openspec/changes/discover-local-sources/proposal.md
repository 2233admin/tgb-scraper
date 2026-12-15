## Why
The installed tool should report its supported sources, local evidence and prerequisites without confusing the release inventory with live health.

## What Changes
Add `sources [--market MARKET] [--type TYPE] [--include-registered]`. Filters intersect; packaged commands, external bridges, source distribution and inventory-only rows remain distinct.

## Capabilities
### New Capabilities
- `source-discovery`: offline filterable discovery with workspace-local snapshot metadata.

## Impact
Installed CLI and release export, no acquisition or database migration.
