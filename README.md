# animesubinfo2

Tools for [AnimeSub.info](https://animesub.info) 2.0, as a uv workspace.

| Package                                    | What it is                                    |
|--------------------------------------------|-----------------------------------------------|
| [`animesubinfo2`](packages/animesubinfo2/) | Core library: async client, matching, caching |

## Development

```bash
uv sync --all-packages --all-extras
uv run pytest                 # offline suite
uv run pytest -m live         # against the real site (rate-limited)
uv run basedpyright
uv run ruff check
```

CI runs all of these except the live tests, with the test suite on the oldest and
newest supported Python versions.

Supported Python versions run from the one embedded in the current stable Kodi
(3.11, Kodi 21) to the newest release (3.15), which is also the version in
`.python-version` that the workspace develops on. To check the oldest one:

```bash
uv run --python 3.11 --all-packages --all-extras pytest
```
