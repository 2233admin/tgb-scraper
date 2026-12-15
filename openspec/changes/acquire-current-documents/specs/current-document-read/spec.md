## ADDED Requirements

### Requirement: Read one current document without history or bulk storage
The installed CLI SHALL expose announcement, industry, strategy and policy selections, separately identify verified body and directory outcomes, and request only current metadata and a bounded number of same-document resources. It SHALL NOT run a historical schedule or archive publisher records.

#### Scenario: Current original available
- **WHEN** a selected original can be matched and every PDF page yields text or the official HTML body is identified
- **THEN** return provenance and a digest; include the extracted body only when requested

#### Scenario: No verified body
- **WHEN** a directory has no admissible original or the requested document cannot be verified
- **THEN** report the limitation rather than count the row as full text or search prior dates

#### Scenario: Date known for archive lookup
- **WHEN** a caller supplies a source, key and publication day
- **THEN** replay only that day's captured unit and preserve its receipt validation
