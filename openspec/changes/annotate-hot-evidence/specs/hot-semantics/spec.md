## ADDED Requirements

### Requirement: Evidence-bound classification
The cleaner SHALL retain observation identity, send only temporary identifiers and selected text, and keep generated labels separate from raw observations.

#### Scenario: Reordered replies
- **WHEN** models return the same labels in different order
- **THEN** map by exact identifier, check contiguous source spans and preserve source order

#### Scenario: Disagreement or invented quote
- **WHEN** a label differs or evidence is not a unique source substring
- **THEN** withhold any final label and do not rewrite original values

### Requirement: Bounded direct transport
Both model calls SHALL share a request budget, with no implicit fallback to global HTTP proxy settings.

#### Scenario: Remote failure
- **WHEN** a provider returns a retryable failure or invalid envelope
- **THEN** do not silently fabricate a result or drop observations

### Requirement: Replay original replies without rewriting evidence
A batch SHALL accept bare JSON or a single JSON Markdown fence, including a trailing plain explanatory note. Conflicting or invented evidence MUST NOT produce an accepted label.

#### Scenario: Valid adjacent row and incorrect issuer
- **WHEN** the quote for one issuer has changed by one character
- **THEN** only that row fails evidence verification and the result identifies the failing model

#### Scenario: More than one result
- **WHEN** a provider returns another code block or an extra JSON value after a fence
- **THEN** the group is held for review without selecting one value
