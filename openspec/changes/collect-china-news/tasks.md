## Implementation
- [x] Wire the bounded Chinese sources and implement local repeatable headline capture.
- [x] Expose offline retrieval, retain existing latest-news behavior and build a local wheel.
- [x] Exercise original questions against a real fresh workspace and verify geographic filtering, duplicate suppression and error handling.

Final local wheel 0.1.0a20 SHA-256 `5d357fc64785bf59d192be0a3cc4863c781bb0f17b1f3ff6711bea7f93e1d9ae`. Verified against exported runtime bytes. Installed run from an empty workspace at 2026-12-10T23:47:50Z: 17 unique finance URLs and 2 unique crypto URLs. Installed `research --offline` returned 2 finance headlines for 商务部, 2 crypto titles, and no match for 比特币ETF. The crypto dates are publisher search-index dates, not fresh wire timestamps. The focused pytest suite passed 34 tests and 33 subtests, including same-input replay, revisions, malformed pages and an unrelated Chinese-language foreign headline.
