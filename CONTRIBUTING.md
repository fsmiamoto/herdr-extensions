# Contributing

Keep changes focused and include regression tests for behavior changes.

```sh
make setup
make format
make check
```

Use Python 3.11+ and fzf 0.60.0+; CI's tested fzf release is 0.74.4. Python runtime
dependencies must stay standard-library-only. Ruff and mypy are development tools,
not plugin dependencies. Update `uv.lock` with `uv lock` when changing dependencies;
review and include the lockfile with the change.

Preserve plugin IDs, manifest entrypoints, and the sibling `shared/` layout.
Keep commands argv-only, treat Herdr IDs as opaque for targeting, and test failure
and cancellation paths. Do not silence type errors with broad ignores or casts.
The two test imports marked `noqa: E402` intentionally follow dynamic picker
loading, which establishes the shared module import path.

See [architecture](docs/architecture.md) for invariants and [testing](docs/testing.md)
for coverage and manual checks. Live Herdr testing requires a disposable session;
never alter user-owned panes or agent state as part of automated checks.
