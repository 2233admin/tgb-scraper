# Collector availability

The CLI can read local observations or fetch one current financial report or flash. All acquisition is opt-in; nothing starts automatically. No production registry or historical records travel with this software.

| Area | Included here | Requirements / limits |
|---|---|---|
| Domestic financial news | Installed CLI: `news latest article` and `news latest flash` | Public current pages only. The report and rolling brief use distinct parsers; each invocation emits one item with its origin link and publisher time. |
| Mainland finance and crypto headlines | `news sync-china`, then `news search-china finance` or `news search-china crypto` | China News finance RSS and the first title-search pages for 虚拟货币 and 稳定币. Title, source date and original link; not a continuous or complete wire. |
| Current mainland documents | Installed CLI: `documents latest {announcement,industry,strategy,policy} [--text]` | Fetch one item. PDF extraction uses the optional `pdf` extra. Directory metadata is explicitly distinct from a matched full body. |
| News feeds | `rss/public_rss.py` and its reviewed feed list | Standard library. Read a single feed; summaries are not original article bodies. See `--help`. |
| Federal Reserve statements and SEC ETF listing approvals | `official-history/collect.py` | Install that folder's requirements. Only the reviewed dates in its README are supported. ETF approval notices are not issuer filings. |
| SEC 8-K | `sec/sec_filing.py --workspace <directory> <CIK>` | Install `sec/requirements.txt` and set `SEC_USER_AGENT` to your organization and contact email. Scanned PDFs may require extra OCR support. The separate `filings manifest` command only reads the stored index. |
| Market and crypto | CLI bridge for five pinned OpenAlice scripts | Supply Node, the exact upstream files, network access and the provider's own credentials when required. No upstream implementation bundled. |
| Other registered feeds, archives and jobs | Inventory only unless also named above | The inventory reports dependencies in the originating system, not installed support. Production schedules, provider quota configuration, browser-session and authenticated collectors are withheld. |

The `history`, `news`, `hot`, Rust and standalone groups can overlap. Count registrations only within a group. External sources decide whether you can fetch, store, train on or redistribute their content. An open software license does not decide this for them.
