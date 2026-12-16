## ADDED Requirements

### Requirement: Standalone mapping
The mapper SHALL preserve existing row keys, field types and publication evidence without starting a browser or loading market data.

#### Scenario: Repeat one document and retain distinct scopes
- **WHEN** an upstream key is repeated in one scope and then in another
- **THEN** the shard keeps its most recent row per code and the other scope remains independent

### Requirement: Explicit offline hot snapshots
The system SHALL index only the requested configured board and read it without a live acquisition.

#### Scenario: Source unavailable after indexing
- **WHEN** the source shard is offline after a successful build
- **THEN** text lookup and full-filter summaries use the prepared snapshot

#### Scenario: Ambiguous or wrong board
- **WHEN** the selector has no unique board or the shard contains another board
- **THEN** fail the build without losing the old snapshot
