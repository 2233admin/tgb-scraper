## ADDED Requirements

### Requirement: Capture one current SEC filing
The tool SHALL select one recent unamended 8-K by issuer, relate its primary and supported exhibits to the same accession, and record uncollected index entries explicitly without starting historical collection.

#### Scenario: Issuer release accompanies the filing
- **WHEN** the SEC index identifies a primary document and an HTML EX-99.1
- **THEN** the tool retains distinct official bytes and extracted text for both, with hashes and source URLs

#### Scenario: Filing cannot be verified
- **WHEN** SEC rejects a required request or the index disagrees with the filing identity
- **THEN** the command fails without publishing a completed local package
