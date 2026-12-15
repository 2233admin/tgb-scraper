## Implementation
- [x] Establish current public article and brief contracts; distinguish full body from summary.
- [x] Ship installed command, deterministic regression fixtures and operator examples.
- [x] Run installation, package checks, regression suite and current live sample of each kind without history.

Local wheel 0.1.0a2, SHA-256 `25e4e823fee231fb8eb8dd778d021d2c9ee9d2bb9bd912927e6d24becba8d08f`. Built from exported sdist using `uv build --offline`; `verify_dist.py` checked names and bytes (32 source files, 34 sdist files, 18 wheel files). Gitleaks reported no hits. Six stdlib-only parser/transport tests on CPython 3.15.2 and the installed synthetic CLI smoke passed.

Installed console script in an isolated CPython 3.15.2 environment, outside checkout, no data workspace, no credentials. On 2026-12-09 `news latest article` observed https://www.chinanews.com.cn/cj/2026/12-09/10745853.shtml at 23:20:07 +08:00; published 22:43:45. Five paragraphs, 585 characters including separators; matched byline, final paragraph and terminal marker; no recommendations or image caption. Text SHA-256 `e1352c24ae185011c981e1067307160e821479763848f089857e9b945b28aa77`. `news latest flash` observed https://wallstreetcn.com/livenews/3212864 at 23:20:11 +08:00; published 23:12:12. 131 characters, mainland futures night close; SHA-256 `a1a82664c0e240fa2851e8ea3e06be2e739a844fa259a936d8af698712f2ac73`. The selection is the first qualifying free domestic-market item in the current batch, not every newest headline. No history, cache writes, public release or publisher data bundled.
