## Context

`hot_crawler.py` loads PyArrow and collector dependencies even for its registry list. The history launcher invokes root scripts and locates SQLite files relative to itself. Two Windows credential lookup names contain the former product name. They identify stored credentials, not a brand.

## Decisions

One checkout, one product entry (`news_and_market_data` in Python), data domains before providers. Share job definitions with the existing crawler, not a second catalog. Market is a filter, not a second repository. Keep source checkout paths because the registry, optional OpenAlice scripts and private archives live there. Preserve operator scripts until external users have migrated; do not change their defaults here. News readback must reuse the existing integrity and reference-only checks. Filing inspection reads only a previously captured accession. Market feed requests retain Stdio JSON v1 unchanged. Python 3.15 is the target for the new entry; collectors keep their existing dependency environments.

## Limits

This change does not unify fetch protocols, train on cached data, move the checkout, publish a package, or change bindings. Shared standard files `_standards/repo-standard.md` and `_standards/kit/` are unavailable.
