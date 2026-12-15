## Context

The FMP Stdio child consumes a trimmed environment variable; the SEC collector in the sdist consumes a contact header. Local snapshot readers consume neither. The public parser is shared with the checkout wrapper.

## Goals / Non-Goals

From the installed CLI's help, find a provider and the next safe action. Do not persist secrets, test accounts, probe operator stores, change feed transport, or imply all operator collectors ship.

## Decisions

Use argparse and the existing environment contracts, not dotenv, a secrets database, or an interactive wizard. Print human-readable help with topic names, shell-scoped examples and an offline recheck. Share the existing bridge prerequisite checks with `sources`. For SEC report only presence, not verification of contact, dependencies or entitlement.

## Risks / Trade-offs

A child cannot set its parent environment. Examples prompt in the user's shell; the guide never accepts key values. Source-only and local archive commands must not imply live collector installation.
