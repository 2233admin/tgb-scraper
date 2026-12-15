## ADDED Requirements

### Requirement: Verified direct lookup by source and key
The installed CLI SHALL read a cached article without a date using a persistent local-only key index, not repeated enumeration of units or compressed payloads.

#### Scenario: Complete index
- **WHEN** a caller requests an existing or missing key without a date
- **THEN** a hit verifies one target receipt and returns the original locator and usage status; a miss verifies no payloads

#### Scenario: Old or changed archive
- **WHEN** the archive is not indexed or a captured checkpoint is added, replaced or removed
- **THEN** the tool atomically reconciles the necessary local mappings before declaring a hit or miss, failing explicitly when it cannot establish a complete index
