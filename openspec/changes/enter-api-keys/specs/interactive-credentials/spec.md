## ADDED Requirements

### Requirement: Enter a key at the point of configuration
The CLI SHALL offer hidden interactive input directly in config for FMP, and identify operator consumers of Jin10, official TuShare and Replay as separate credentials. It SHALL use protected current-user storage and never accept key values as arguments or redirectable stdin.

#### Scenario: Save and use in a later invocation
- **WHEN** a user enters a key for a supported provider and then starts a new process
- **THEN** its designated consumer can use that value without exposing it; a nonblank provider environment override wins.

#### Scenario: Cancel or unsafe input
- **WHEN** a user cancels, leaves the prompt blank, declines replacement, or lacks a secure terminal or backend
- **THEN** no existing credential is changed and no live API is called.
