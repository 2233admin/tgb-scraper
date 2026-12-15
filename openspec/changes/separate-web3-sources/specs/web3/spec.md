## ADDED Requirements
### Requirement: Independent Web3 sources
The CLI SHALL read protocol reference text independently of news websites and return attributable explanations offline. It SHALL distinguish industry coverage, project announcements, software releases and reference material.

#### Scenario: Cross-source question
- **WHEN** a user looks up a project in a prepared workspace
- **THEN** matching reference and release records identify their own kind, authoring source and date basis.

#### Scenario: Publisher outage
- **WHEN** a source fails validation or is unavailable
- **THEN** its previous snapshot remains available and the run reports a partial failure.

#### Scenario: Domestic news
- **WHEN** the user asks for mainland news
- **THEN** neither Chinese-language global coverage nor reference texts appear as domestic news.
