## Why
Researchers need reproducible compound filters over a current US listing snapshot without re-fetching prices or replaying history as rules change.

## What Changes
- Add explicit market refresh-us and offline market screen-us commands.
- Support the Nasdaq stock screener export as the broad universe. Also accept a local Yahoo Most Actives JSON response from a user entitled to use it as a distinct, bounded universe with additional fields. Keep the source visible; never silently join or substitute a different universe.

## Capabilities
### New Capabilities
- `current-us-screen`: screen current local observations, not executable quotes.

## Impact
Installed Python CLI, release export, workspace data/market/us-screen/latest.sqlite3. No changes to OpenAlice protocols, history jobs or order submission.
