## ADDED Requirements

### Requirement: Fetch current financial reports and flashes separately
The installed CLI SHALL return one item of the requested kind from a public current feed, with source, publication time, origin URL, text and usage status. It SHALL NOT query an archive, follow pagination or silently substitute a summary for article text.

#### Scenario: Publisher article
- **WHEN** the caller requests an article
- **THEN** read one current section and at most one matching publisher detail and return the article body without unrelated footer text

#### Scenario: Flash
- **WHEN** the caller requests a rolling brief
- **THEN** return a single timestamped brief separately labeled, without following detail or continuation links

#### Scenario: Source refused or format changed
- **WHEN** the request is rejected, the response exceeds the byte limit or required content cannot be verified
- **THEN** fail without publishing a record or querying another page
