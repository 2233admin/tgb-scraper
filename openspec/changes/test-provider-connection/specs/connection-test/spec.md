## ADDED Requirements
### Requirement: Test data access without starting collection
The CLI SHALL offer a test after saving a credential and a standalone test for configured sources. Only a validated nonempty response may establish data access.

#### Scenario: User declines
- **WHEN** the user declines after saving
- **THEN** no network request is made and the credential remains saved.

#### Scenario: User confirms
- **WHEN** the user requests a test
- **THEN** at most one business data call is attempted for the selected provider, never paging or starting backfill, and the result identifies the tested scope.
