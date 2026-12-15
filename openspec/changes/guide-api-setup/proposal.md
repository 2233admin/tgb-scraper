## Why

Installed help offers no API setup path. FMP configuration appears late in the public README; SEC contact configuration lives with the collector. Operator tokens are easily confused with requirements for offline queries.

## What Changes

Expose one read-only, offline first-run guide in CLI help and both READMEs. Document only inputs consumed by the corresponding implementation; do not create a key store, invoke collectors or change acquisition.

## Capabilities

### New Capabilities
- `api-setup`: discover credential requirements and the next local setup step.

## Impact

CLI parser, source discovery checks, public distribution and its installation smoke.
