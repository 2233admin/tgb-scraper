## Why
Verify a single recent issuer 8-K and its exhibits from official EDGAR, not just directory metadata.

## What Changes
Add an opt-in CLI mode for a single CIK, with a bounded current submissions lookup, filing-index validation and separate local raw and readable files. No scheduled source, backfill, publishing or training admission.

## Impact
The existing crawler CLI gains a mutually exclusive mode. Only a private reference directory is written.
