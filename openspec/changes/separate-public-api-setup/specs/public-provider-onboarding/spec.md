## ADDED Requirements

### Requirement: Separate public enrollment from private connectivity
The public distribution SHALL provide official signup guidance for supported keyed sources, keep no-key sources free of credential prompts and exclude known maintenance routing and authentication metadata from every released artifact.

#### Scenario: New public FMP user
- **WHEN** a user chooses to apply for FMP in the terminal
- **THEN** the CLI gives the official signup and key location before any secret entry, allows cancellation or return to hidden entry in the same session and requests at most one symbol sample only on affirmative consent.

#### Scenario: Keyless US data
- **WHEN** the user selects public US quotes or SEC filings
- **THEN** the CLI explains the first usable command and any contact header without requesting an API key.

#### Scenario: Contaminated public output
- **WHEN** a staged export, wheel or sdist member includes a known maintenance endpoint or credential binding
- **THEN** release validation fails without printing the credential.
