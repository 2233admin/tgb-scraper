## ADDED Requirements

### Requirement: Offline record queries
The installed tool SHALL return source-attributed records from explicitly prepared local snapshots without a date, provider access, discovery scans or backfill.

#### Scenario: Lookup in a prepared snapshot
- **WHEN** a user filters a prepared dataset by key, label, date or words
- **THEN** return a bounded deterministic page of projected records and the prepared scope.

#### Scenario: Material boundaries
- **WHEN** a stored item is a reference, excerpt, observation, restricted detail or split training row
- **THEN** retain that meaning and never substitute a fetched or invented body.

#### Scenario: Missing and failed preparations
- **WHEN** a scope is missing, or input validation fails during replacement
- **THEN** distinguish missing scope from a successful empty query and never replace a good scope with a partial import.
