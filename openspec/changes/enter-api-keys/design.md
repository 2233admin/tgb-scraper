## Context
Jin10 and the Replay history task already use current-user Windows generic credentials. FMP receives a child environment, and TuShare Pro's issuer is distinct from Replay. SEC needs contact information, not a key; CoinGlass input is a local frozen archive.

## Goals / Non-Goals
Save and reuse without retyping, exposing a key, writing plaintext, or starting collection. Do not create a remote secrets service, silently import keys or offer sinks without consumers.

## Decisions
Reuse pywin32-ctypes 0.2.3 (the existing operator dependency) and the Win32 Generic API; environment-only use remains portable. Keyring plugin discovery or a custom ctypes binding adds unnecessary backend/ABI risk. Save only one fixed target, using the current user's local-machine persistence and UTF-16LE compatible with existing jobs. An explicit replacement confirmation protects previous entries. The guide itself does not enumerate credentials. Only the verified FMP bridge gets its key in a separate child environment.

## Risks / Trade-offs
Same-account programs can read that user's credentials. In other OSes saving is unsupported rather than using an unprotected fallback. Ordinary offline queries do not need the binding. Setup neither proves subscriptions nor charges an account.
