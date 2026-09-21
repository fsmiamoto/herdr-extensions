# Testing

## Automated checks

From the repository root, install uv and fzf **0.60.0+**, then run:

```sh
uv sync --frozen
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv run --frozen python -m unittest discover -s tests -v
```

`make check` runs the same checks with frozen dependency resolution and never
reformats source. Ruff covers source and tests. Mypy covers all five runtime
modules, using explicit module bases to distinguish the duplicate `picker.py` and
`open.py` names without changing runtime imports. Tests dynamically load scripts
and are outside mypy's scope.

GitHub Actions runs on Linux and macOS with Python 3.11, 3.12, and 3.14, installs uv
and dependencies from the lockfile, and downloads checksum-verified upstream fzf
**0.74.4**. System package-manager fzf versions may lack `--accept-nth`. The real-fzf
test checks presence and version and **fails**, rather than skipping, when missing
or older than the supported baseline. It clears user fzf options for isolation.

The suite uses temporary filesystem fixtures, planned fake subprocess responses,
and real Unix PTYs. It does not start Herdr, connect to its server, or mutate live
workspaces/configuration. Herdr itself need not be installed to run checks.

Coverage includes:

- Manifest IDs, entrypoints, popup declarations, and argv-only openers.
- Project discovery, symlinks, path preservation, canonical workspace reuse,
  deterministic duplicate matching, fresh lookup, cancellation, and errors.
- Real fzf filtering: type `cv`, observe a matching row, and accept it.
- Status-independent agent inclusion, workspace fallbacks, worktree lookup/cache
  identity, branch preference, lookup failure isolation, and metadata freshness.
- Display collisions after clipping, missing titles, controls, color opt-out,
  Unicode cells, narrow layouts, continuation pages, and label/input properties.
- Exact target revalidation and focus calls.
- Attention's real raw-TTY rendering/input: paging, multi-character labels,
  backspace, Escape, narrow output, CRLF, and terminal-mode restoration.

## Manual acceptance testing

Automated PTYs do not cover Herdr's surrounding popup, key registration, or
client-local completion indicators. For changes to integration or presentation,
use an **isolated, disposable Herdr session** and record the Herdr version and
viewport sizes. Do not inject synthetic events into user-owned agents.

Suggested checklist:

1. Link both plugins from the complete checkout; verify action/key registration.
2. Projects: search a direct child with spaces/Unicode, create its workspace, then
   reopen and confirm reuse. Escape must preserve focus and workspace counts.
3. Attention: create test-owned agents across multiple workspaces/statuses; verify
   workspace/branch context and jump to the exact selected pane.
4. Exercise a second page, duplicate labels, and narrow/wide viewports (for example
   80×30 and 140×40). Context should repeat without overflowing the popup.
5. Escape must preserve focus, pane counts, and split geometry. Remove a target
   while the popup is open; selection must not jump to a different pane. Check
   empty-list dismissal.
6. Unlink and remove only test-owned resources.

Previous isolated Herdr 0.9.1 acceptance runs covered Attention jumps, paging,
workspace/branch gutters, clipped-name disambiguation, shared checkouts, narrow/wide
popups, Escape, stale targets, and empty lists. This is historical coverage, not a
claim that CI or every subsequent change reruns live Herdr. Detached/linked
worktree variants, metadata failures, unusual Unicode, and color opt-out are
covered by fixtures rather than live-server fault injection.
