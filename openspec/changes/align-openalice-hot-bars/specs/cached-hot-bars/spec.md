## ADDED Requirements

### Requirement: Serve verified daily bars offline
The provider SHALL answer protocol 1 `getConfig` and `getBars` from the most recent attempt for the requested ticker. It SHALL require a tagged Eastmoney daily/backward receipt, replay its checksum, reject malformed OHLCV, and never trigger acquisition.

#### Scenario: Workspace reads a snapshot
- **WHEN** the host requests a date window for a symbol with a qualifying snapshot
- **THEN** it receives strictly ascending daily bars with UTC millisecond timestamps, using native OHLCV.

#### Scenario: Cache is not usable
- **WHEN** there is no matching receipt, its provenance is unknown, or its latest attempt failed
- **THEN** return a protocol error rather than fetching, inventing bars, or silently replaying stale data.
