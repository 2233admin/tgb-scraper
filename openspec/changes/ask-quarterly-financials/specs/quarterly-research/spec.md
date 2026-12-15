## ADDED Requirements
### Requirement: Installed quarterly research dialogue
The installed program SHALL accept Chinese questions about quarterly operating cash flow, cash capital expenditure and free cash flow without a model service. It SHALL identify the actual comparable reporting period and preserve the companies for a prior-year follow-up.

#### Scenario: First question in a new workspace
- **WHEN** the user enters two companies and omits the date
- **THEN** fetch public SEC evidence for their latest supported common period, show both original inputs and compute their difference; when periods do not match or one company is missing do not rank the companies.

#### Scenario: Evidence and offline replay
- **WHEN** previously saved figures are requested offline
- **THEN** verify the stored evidence, recompute the result without network and identify the source records and their dates.

#### Scenario: Attributing a change
- **WHEN** the user asks why
- **THEN** distinguish arithmetic from short, attributed quotations from the period's filings or official earnings announcements, and mark unverified explanations instead of inventing them.

#### Scenario: Contact choice in the interactive dialogue
- **WHEN** the reader asks for a quarter without setting a SEC contact
- **THEN** offer offline reading only for verified rows available for this question, identify partial coverage before the choice, allow cancellation without a network request, and accept another question without restarting.

#### Scenario: Reading a comparison
- **WHEN** the dialogue presents results as text
- **THEN** state the requested metric, amounts, dates and comparability before the detailed filing evidence, label cached answers as not checked for updates, and keep the one-shot JSON contract unchanged.
