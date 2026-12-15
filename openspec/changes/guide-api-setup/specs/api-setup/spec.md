## ADDED Requirements

### Requirement: Discover optional API configuration from installed help
The CLI SHALL advertise an offline API configuration guide with actionable shell instructions, no secret values in its output, and a distinction between installed, externally supplied, source-only and operator-only capabilities.

#### Scenario: Fresh install
- **WHEN** a user with no credentials follows top-level help in an empty workspace
- **THEN** the guide identifies key-free operations and shows how to configure FMP and the SEC contact without fetching or writing data.

#### Scenario: Variable set, prerequisite missing
- **WHEN** a nonblank FMP variable is present but the pinned script is missing or altered
- **THEN** the guide reports the local prerequisite separately from key presence without claiming a successful API connection or disclosing the value.

#### Scenario: Looking for a paid source
- **WHEN** the user chooses Jin10, TuShare or CoinGlass
- **THEN** the guide distinguishes operator acquisition from available key-free local reads and does not inspect an operator credential store.
