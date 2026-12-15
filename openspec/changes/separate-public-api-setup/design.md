## Context
The package and maintenance launcher previously shared an issuer list, vault map and sample transport. A known private relay shipped despite a clean generic secret scan.

## Goals / Non-Goals
First-time public installation must not need operator accounts or knowledge of them. No new provider, browser automation, backfill or changes to legacy credential targets.

## Decisions
Use the existing standard-library configuration CLI and Windows secure-entry implementation. Inject checkout-only dispatch at the checkout entry, never load code from the selected workspace. Share transport/credential mechanics, not issuer identities. Official registration is a printed first-party URL; only the human registers or subscribes. Fixed-host one-sample requests remain opt-in after saving. Source, archive members and generated metadata have the same release restriction.

## Risks
Private address metadata is not a secret-scanner signature. Run the custom gate and Gitleaks; neither substitutes for the export allowlist. Official entitlement and third-party terms are not validated by installation tests.
