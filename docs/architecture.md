# Architecture

## Layout and execution

`projects/` and `attention/` are independent manifest-declared Herdr plugins. Each
`open.py` asks Herdr to open its `picker` popup; the manifest runs `python3 picker.py`
inside that plugin's directory. Both pickers add the sibling `shared/` directory
to their import path. Keep this layout intact; there is no installed Python package.

`shared/herdr_api.py` provides an argv-only subprocess runner and JSON CLI adapter.
Herdr injects `HERDR_BIN_PATH`; no selected path or returned value is evaluated by
a shell. Response validation rejects malformed top-level data and required lists.
Cosmetic Attention metadata is best-effort; missing identity data is an error.

## Projects

Root precedence is environment, plugin configuration file, then `~/Code` (see the
[README](../README.md)). Only direct child directories are listed, including
symlinks resolving to directories. Files, file symlinks, and nested descendants
are excluded. Entries are sorted by filesystem-encoded name.

fzf receives NUL-delimited records containing a snapshot index and a display name.
`--with-nth` hides the index, `--nth` searches the transformed visible name, and
`--accept-nth` returns the original index. Selection resolves back to the exact
original path, preserving spaces, tabs, newlines, Unicode, and non-UTF-8 filesystem
bytes without trusting fzf's display text. Do not change these field options
without running the real-fzf regression test.

After selection, Projects verifies the directory still exists and performs a
fresh workspace lookup. Herdr's `worktree.checkout_path` identifies an explicit
checkout even if a shell has changed directories. Without that metadata, the
cwd of the lowest-public-number pane in the first tab supplies the root and can change after
`cd`. Canonical paths determine reuse. Duplicate matches are ordered by workspace
public number, then workspace ID. Projects runs `workspace focus ID` for a match
and `workspace create --cwd SELECTED_PATH --focus` otherwise.

An advisory lock on `projects/picker.py` serializes lookup through focus or
creation for callers of `activate_project` sharing the same installation.
Unrelated workspace commands can still run concurrently.

## Attention

### Snapshot and targeting

Every invocation reads a new `agent list`. All detected agents are included:
`done`, `blocked`, `working`, `idle`, `unknown`, missing, and future statuses. Idle
is not treated as done. Sorting groups workspace, tab, and pane IDs; labels and
targets remain fixed during the invocation. No seen/acknowledgement state is saved.

Labels start with home-row letters, then remaining letters and digits. Up to 36
agents use one character. Larger lists use equal-width multi-character labels,
so no label prefixes another. Labels remain valid across pages.

Before a jump, `agent get PANE_ID` must report the exact same opaque pane,
workspace, and tab IDs; then `agent focus PANE_ID` performs the jump. Display
suffixes and numeric sorting hints never become targeting identifiers. Validation
and focus are separate CLI calls, not an atomic operation; a target can still
disappear between them. Projects' lookup and focus/create have similar race limits.

### Workspace and worktree context

Fresh, read-only `workspace list` metadata maps exact IDs to labels. Missing or
failed metadata falls back to an agent cwd basename, then workspace ID, without
excluding agents. A workspace uses one consistent fallback even if agents have
different cwds.

Read-only `worktree list --workspace ID` probes only workspaces with detected
agents. Ordinary Git-root workspaces are included even when optional workspace
`worktree` metadata is absent. A supported branch is preferred over the repository
label; detached or branchless rows use their label.

Per-popup caches use authoritative `workspace.worktree` repository/checkout
metadata, exact returned `open_workspace_id`, and response source identity.
`source.source_checkout_path` identifies the queried checkout even when its row's
`open_workspace_id` names another workspace sharing that checkout. Agent cwd never
establishes checkout identity or suppresses another workspace's lookup.

Failures are deduplicated only by known repository or checkout metadata.
Otherwise each unknown workspace gets one lookup, not one per agent. Missing or
failed lookup falls back to the workspace checkout basename, or a blank line
without checkout metadata. Cosmetic failures never exclude agents. Results are
fixed for the popup and refreshed on its next invocation.

### Rendering

The popup requests 90% width and 24 rows. A workspace gutter, divider, reverse-video
jump labels, task/title, and muted agent subtitle form two-line rows. Missing
titles fall back to agent names; identical subtitles are omitted. Worktree/branch
context appears beneath workspace labels and repeats on continuation pages.

Workspace names and task/agent pairs that collide **after cell clipping** receive
short workspace or tab/pane ID suffixes, including cross-page collisions. Normal
rows do not contain debug fields or absolute cwds. Very narrow terminals share a
context row between workspace and worktree, prioritizing it over the subtitle;
extremely small widths necessarily clip context.

Control characters become `?` before layout. Cell widths use conservative stdlib
estimates: ambiguous characters take one cell, combining marks stay with their
base, and zero-width joiners are sanitized. Styling uses the terminal palette and
is disabled by `NO_COLOR`. Raw-mode output uses explicit CRLF; terminal settings
are restored on exit.

### Why status is not displayed

Herdr 0.9.1 keeps completion acknowledgement per TUI client, while argv plugins
can only read server-projected status. Attention is navigation, not a reproduction
of a client's completion dots.

Reference implementation: Herdr 0.9.1,
[commit 065ef9d6](https://github.com/herdrdev/herdr/tree/065ef9d6a531c49fb8bee7e818ef837065b21ee9).
Relevant source:

- [Client acknowledgement projection](https://github.com/herdrdev/herdr/blob/065ef9d6a531c49fb8bee7e818ef837065b21ee9/src/client/shell/endpoint_agent_state.rs)
- [TUI `status_icon`](https://github.com/herdrdev/herdr/blob/065ef9d6a531c49fb8bee7e818ef837065b21ee9/src/client/shell.rs)
- [Server `pane_agent_status`](https://github.com/herdrdev/herdr/blob/065ef9d6a531c49fb8bee7e818ef837065b21ee9/src/app/api_helpers.rs)
- [CLI `AgentInfo` fields](https://github.com/herdrdev/herdr/blob/065ef9d6a531c49fb8bee7e818ef837065b21ee9/src/api/schema/agents.rs)
