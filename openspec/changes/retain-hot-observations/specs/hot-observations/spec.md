## ADDED Requirements

### Requirement: Reproducible observations
The interface SHALL preserve receipt identity, capture time, source scope and ordinal independent of content equality.

#### Scenario: Flat counter
- **WHEN** a post is observed with 100, 135 and 135 likes in separate batches and the last receipt is replayed
- **THEN** exactly three observations survive in capture order, with a zero increment at the end

#### Scenario: No observations
- **WHEN** an empty or failed attempt is exported
- **THEN** retain its outcome without inventing a row

#### Scenario: Invalid metadata
- **WHEN** the receipt has a different source, invalid digest, ambiguous time or incompatible mapping
- **THEN** do not overwrite existing data
