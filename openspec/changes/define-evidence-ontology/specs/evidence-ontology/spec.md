## ADDED Requirements

### Requirement: Identity and evidence
The model SHALL distinguish a named object, an event, a revision and a supported statement.

#### Scenario: Reprints and corrections
- **WHEN** two sources repeat a wire and one corrects a number
- **THEN** both observations remain, one known origin counts once and earlier evidence remains intact

#### Scenario: Non-financial operations
- **WHEN** a job fails and a retry succeeds
- **THEN** two events retain their distinct identities and refer to one job without a security code

### Requirement: Historical visibility
The model SHALL expose only accepted, supported, available and valid assertions at the requested cutoff.

#### Scenario: Late or disputed claims
- **WHEN** proof arrives late or two accepted values are incompatible
- **THEN** the historical result withholds the unsupported or disputed conclusion without dropping its evidence

#### Scenario: Replay
- **WHEN** an evidence locator for the same revision and statement is ingested twice
- **THEN** the duplicate cannot increase support counts
