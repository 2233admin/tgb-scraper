## ADDED Requirements

### Requirement: Collect and query China-related headlines
The CLI SHALL read bounded public publisher lists for financial and crypto news, retain qualifying headlines with publisher, publication time and original link, and allow offline lookup without contacting a provider.

#### Scenario: Overseas-only Chinese report
- **WHEN** a publisher lists a Chinese-language story with no identified China subject
- **THEN** the collector excludes it even if it mentions cryptocurrency.

#### Scenario: Repeat or revise a headline
- **WHEN** the same source URL appears again
- **THEN** identical metadata does not add a record, and changed headline metadata remains distinguishable from a new story.

#### Scenario: Source failure
- **WHEN** a publisher cannot be parsed or fetched
- **THEN** the command distinguishes that failure from zero eligible records and preserves earlier observations.
