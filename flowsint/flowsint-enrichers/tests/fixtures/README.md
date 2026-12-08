# Fixtures

`engine_run_username.json` is a `POST /api/runs` answer from the EDITH engine for the
username `torvalds` (depth 2, budget 60): 6 entities, 5 edges, every edge from
`github_username`, `has_account` at 0.63 and the rest at 0.72 (all "possible"), and
`incomplete` = `reddit_username: 403`, `npm_username: 401`.

**Reconstructed, not captured.** The engine's own capture lives at
`edith-v2/tests/fixtures/engine_run_username.json`, which this repo can't read. This
copy was rebuilt from the field-by-field summary in the PR 18 review; ids and the
avatar URL are placeholders. Replace it byte for byte with the engine's file; the
tests only rely on the shape and the numbers above.
