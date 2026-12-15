## ADDED Requirements

### Requirement: Screen locally observed US securities
The tool SHALL replace one latest snapshot only after source validation, apply safe numeric expressions offline, and distinguish unavailable fields, unknown values and zero matches.

#### Scenario: Same snapshot, different rules
- **WHEN** two rules are evaluated without a refresh
- **THEN** both receipts name the same snapshot, source, universe size and observation time and return only definite matches with their field values.

#### Scenario: Missing data or invalid refresh
- **WHEN** an input field is null or an entire field is absent from the source contract
- **THEN** null comparisons cannot independently establish a match and unsupported fields produce an explicit error.
- **WHEN** the next refresh fails validation
- **THEN** the previous valid snapshot remains usable without network access.
