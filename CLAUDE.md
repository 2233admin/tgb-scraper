## Skill routing

When a request matches an available skill, invoke it via the Skill tool. Route only to skills in the session's available-skills list; answer directly for quick questions or small scoped edits.

- Product ideas or brainstorming: `/office-hours`.
- Strategy or scope: `/plan-ceo-review`.
- Architecture: `/plan-eng-review`.
- Design systems or design plans: `/design-consultation` or `/plan-design-review`.
- Full plan review: `/autoplan`.
- Bugs or errors: `/investigate`, unless one read-only check confirms the cause and a narrow fix. In that case, fix it and run the focused test.
- Site QA: `/qa` or `/qa-only`.
- Code review: `/review`.
- Visual polish: `/design-review`.
- Ship or open a PR: `/ship`. Merge and deploy require `/land-and-deploy` from the user.
- Save or resume work: `/context-save` or `/context-restore`.
- Write a backlog-ready spec: `/spec`.
