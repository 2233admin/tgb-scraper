## ADDED Requirements
### Requirement: Source-scoped public history lookup
The installed dialogue SHALL query supported public history sources without a user-supplied exact date, a seeded archive or a secret. Each returned record SHALL identify its source and business date; each lookup SHALL describe its actual coverage and observation time.

#### Scenario: Cold workspace security lookup
- **WHEN** a reader asks why a stock previously appeared in the dragon-tiger list by name or code
- **THEN** in online mode return only matching dated source records and keep distinct reasons; do not download or create a day archive.

#### Scenario: Limits and uncertainty
- **WHEN** a source provides only a finite window, issue, page, or reviewed collection
- **THEN** disclose that scope and distinguish verified no matches within it from network, access, response or identity failure.

#### Scenario: Local and dated precedence
- **WHEN** the user explicitly requests local records, disables network, specifies an exact day for download, or refers to a previous filing period
- **THEN** the new undated online route must not turn that request into a broader remote search.

#### Scenario: Recurring source acceptance
- **WHEN** a maintainer explicitly runs the live acceptance check with an installed release
- **THEN** enumerate the full audited inventory in a clean workspace, exercise each enabled route through the installed CLI, fail visibly on drift or missing evidence, and report any unsupported source separately.
