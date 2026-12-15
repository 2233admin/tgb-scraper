## ADDED Requirements

### Requirement: Domain commands preserve source contracts
The product SHALL expose an explicit command under its new name for local job discovery, cached news, archived filing inspection and the existing market feed protocol. Help and offline reads SHALL NOT run collectors. Existing credential target names and archive paths SHALL remain unchanged.

#### Scenario: Listing from another working directory
- **WHEN** an operator lists configured jobs through the new entry from outside the checkout
- **THEN** identifiers and markets match the legacy crawler registry and an absent default registry is an error

#### Scenario: Reading existing data
- **WHEN** a user reads a cached article or inspects a captured filing
- **THEN** the command returns the existing article with its reference-only status or the stored filing manifest without fetching data
