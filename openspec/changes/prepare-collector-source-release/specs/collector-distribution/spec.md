## ADDED Requirements

### Requirement: Prepare a clean collector tool
The release process SHALL prepare the collector inventory and export only reviewed code and invented examples. Software licensing SHALL NOT represent redistribution or training rights to upstream records.

#### Scenario: Clean installation
- **WHEN** a user installs the built wheel into a fresh Python 3.15 environment outside the development checkout
- **THEN** local commands read that user's workspace and verify an invented article without accounts or network access

#### Scenario: Collector coverage
- **WHEN** the source distribution is prepared
- **THEN** reviewed collector code and prerequisites are identifiable and discovered but withheld collectors are not claimed as distributed or working
