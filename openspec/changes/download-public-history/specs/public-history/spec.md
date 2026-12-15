## ADDED Requirements

### Requirement: Retrieve and read one selected past day
The installed CLI SHALL enumerate supported sources and example dates offline, fetch only the selected public source, reject mismatched dates, and preserve existing data on failure. It SHALL identify provenance and scope and provide network-free readback.

#### Scenario: User selects a past day
- **WHEN** the installed interactive guide receives a source, a past date and affirmative confirmation
- **THEN** it downloads verified records to the selected workspace and returns a receipt with date, source, scope, completeness and count.

#### Scenario: Assistant operates the CLI
- **WHEN** a terminal-capable assistant uses the noninteractive list, download and read commands in an isolated local installation
- **THEN** it obtains the same records as the guide without collecting credentials or starting a remote service.

#### Scenario: No usable data
- **WHEN** upstream returns an error or rejects the date or does not provide matching records
- **THEN** the CLI exits unsuccessfully without replacing a previous successful receipt.

### Requirement: Exact offline observations after public-source sync
The installed `structured sync` SHALL discover a recent published CSI 300 observation, IF/IO daily bulletin and contract parameters, ES futures-only positions, or a Moutai periodic filing directly from its respective publisher. The receipt SHALL identify the observation date separately from download time and retain the hashed source bytes. `structured get` SHALL read only the exact local source, identifier, date and field, with unit and provenance. A missing field or date SHALL NOT resolve to a nearby record. Expiration dates, premiums, settlements, participant counts in contracts, quarterly revenue and cumulative revenue are distinct fields.
