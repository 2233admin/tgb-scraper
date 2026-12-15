## ADDED Requirements

### Requirement: Offline source discovery
The tool SHALL filter release capabilities by market and data type without calling providers or writing workspace state.

#### Scenario: Query with a stock snapshot
- **WHEN** a market and data type match a source with a matching workspace receipt
- **THEN** report the source, command, field scope, observation time and field coverage, not a live provider health verdict.

#### Scenario: No matching evidence
- **WHEN** an input is absent, invalid, or belongs to another source
- **THEN** no success time is attributed to that source; a disjoint query returns zero results.

#### Scenario: Discovery outside checkout
- **WHEN** the installed wheel runs in an empty workspace
- **THEN** discovery works with packaged metadata and separates inventory-only entries from executable capabilities.
