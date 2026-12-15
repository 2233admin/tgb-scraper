## ADDED Requirements

### Requirement: Separate latest-only market snapshots
The tool SHALL refresh and screen a selected market without touching other venues or the broad US snapshot, and SHALL distinguish session applicability and reference periods.

#### Scenario: Market-specific screen
- **WHEN** a caller refreshes A, US, HK, or crypto symbols and changes their expression
- **THEN** only refresh contacts providers, and results identify source, currency, timestamps and field coverage.

#### Scenario: After-hours without a matching day
- **WHEN** the latest post-market observation predates the regular quote
- **THEN** retain its date and latest published move separately and do not report a current-day after-hours change.
