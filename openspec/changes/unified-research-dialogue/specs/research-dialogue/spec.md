## ADDED Requirements
### Requirement: Unified installed research session
The installed CLI SHALL allow a reader to switch between quarterly cash flow, current news, and date-optional lookup in the workspace's supported history receipts, without restarting or providing a model credential.

#### Scenario: Follow a filing with period-related press coverage
- **WHEN** a reader asks for reporting in the same quarter as a successful filing query
- **THEN** use the actual start/end dates and relevant company aliases, show the matched dated reference and scope, distinguish absent coverage from no matches, and do not infer causation from a title.

#### Scenario: Latest article or flash
- **WHEN** asked for current news or a mainland-market flash
- **THEN** fetch the supported publisher sample, identify the publisher, publication and observation times and source URL, and report errors without falling back to a historical result.

#### Scenario: Search or acquire a day
- **WHEN** a reader asks about saved records by name, code or topic without a date
- **THEN** search verified day receipts without contacting upstream or collapsing distinct reasons; show dates and sources.
- **WHEN** a reader requests a day not yet present
- **THEN** require an unambiguous supported source and past date, confirm before downloading, and read back the saved evidence; in offline mode never fetch.