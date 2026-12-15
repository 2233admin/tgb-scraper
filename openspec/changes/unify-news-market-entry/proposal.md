## Why

Users request news, filings and market data, not a particular scraper. The display name `cn-corpus-kit` and checkout name `tgb-scraper` describe different subsets of the tool.

## What Changes

Use `news-and-market-data` for the product. Introduce one source-checkout Python entry for offline job discovery, cached news reading and market feeds. Keep `hot_crawler.py` and historical storage contracts intact. Provide access to an already archived filing without fetching it again.

## Capabilities

### New Capabilities
- `product-entry`: domain-oriented product CLI.

## Impact

README, command dispatch and offline readers. No remote repository rename, scheduler migration, public package release or data acquisition.
