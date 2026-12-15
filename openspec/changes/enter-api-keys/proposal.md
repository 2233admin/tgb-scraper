## Why
The installed guide describes credentials but cannot accept them. Users need to finish setup in one local terminal interaction and reuse the saved key next run.

## What Changes
- Offer a masked local prompt from `config` and an explicit `config set PROVIDER` shortcut. Existing read-only topics remain available.
- Persist only issuer-specific credentials with live consumers. Environment overrides remain supported. No live validation or change to schedules.

## Capabilities
### New Capabilities
- `interactive-credentials`: local key entry and provider-scoped consumption.

## Impact
Public wheel, checkout operator readers, Windows dependency and package smoke tests.
