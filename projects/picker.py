#!/usr/bin/env python3
"""Pick a direct child of the configured project root and focus/create it."""

from __future__ import annotations

import fcntl
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
from herdr_api import (
    HerdrClient,
    HerdrError,
    Runner,
    SubprocessRunner,
    required_herdr_bin,
)

DEFAULT_ROOT = "~/Code"
ROOT_ENV = "HERDR_PROJECTS_ROOT"
ROOT_CONFIG_FILE = "root"
PUBLIC_ID_ALPHABET = "123456789ABCDEFGHJKMNPQRSTVWXYZ0"
_PANE_NUMBER = re.compile(r":p([123456789ABCDEFGHJKMNPQRSTVWXYZ0]+)$")


class ProjectError(RuntimeError):
    pass


@dataclass(frozen=True)
class WorkspaceRoot:
    workspace_id: str
    workspace_number: int
    cwd: str


def configured_root(env: Mapping[str, str] = os.environ) -> Path:
    value = env.get(ROOT_ENV)
    if value is None:
        config_dir = env.get("HERDR_PLUGIN_CONFIG_DIR")
        config_path = Path(config_dir) / ROOT_CONFIG_FILE if config_dir else None
        if config_path and config_path.exists():
            try:
                raw = config_path.read_text(encoding="utf-8")
            except OSError as error:
                raise ProjectError(
                    f"Cannot read project root config: {error}"
                ) from error
            lines = raw.splitlines()
            if len(lines) != 1 or not lines[0]:
                raise ProjectError(
                    f"Project root config must contain exactly one non-empty line: {config_path}"
                )
            value = lines[0]
        else:
            value = DEFAULT_ROOT
    if not value or "\x00" in value:
        raise ProjectError("Project root must be a non-empty path")
    return Path(os.path.abspath(os.path.expanduser(value)))


def discover_projects(root: Path) -> list[Path]:
    try:
        if not root.is_dir():
            raise ProjectError(f"Project root is not a directory: {root}")
        with os.scandir(root) as entries:
            projects = [
                Path(entry.path)
                for entry in entries
                if entry.is_dir(follow_symlinks=True)
            ]
    except ProjectError:
        raise
    except OSError as error:
        raise ProjectError(f"Cannot read project root {root}: {error}") from error
    return sorted(projects, key=lambda path: os.fsencode(path.name))


def pick_project(projects: Sequence[Path], runner: Runner) -> Path | None:
    if not projects:
        return None
    # Select by an opaque snapshot index. Display names may contain arbitrary
    # filesystem bytes, and fzf replaces invalid UTF-8 in its rendered/output text.
    records = [
        str(index).encode("ascii") + b"\t" + os.fsencode(path.name)
        for index, path in enumerate(projects)
    ]
    payload = b"\0".join(records) + b"\0"
    result = runner.run(
        [
            "fzf",
            "--read0",
            "--print0",
            "--no-multi",
            "--delimiter=\t",
            # fzf applies --nth to the --with-nth-transformed presentation.
            # The visible name therefore starts at field 1, while --accept-nth
            # still selects the opaque field 1 from the original record.
            "--nth=1..",
            "--with-nth=2..",
            "--accept-nth=1",
            "--layout=reverse",
            "--border=none",
            "--height=100%",
            "--prompt=Projects> ",
        ],
        input_bytes=payload,
        inherit_stderr=True,
    )
    if result.returncode in (1, 130):
        return None
    if result.returncode != 0:
        raise ProjectError(f"fzf failed with exit status {result.returncode}")
    selected = result.stdout.removesuffix(b"\0")
    if not selected or b"\0" in selected:
        raise ProjectError("fzf returned an invalid selection")
    try:
        index = int(selected.decode("ascii"))
        return projects[index]
    except (UnicodeDecodeError, ValueError, IndexError) as error:
        raise ProjectError(
            "fzf returned a project outside the displayed snapshot"
        ) from error


def _pane_number(pane_id: object) -> int:
    """Decode Herdr's bijective base-32 public pane number."""
    if not isinstance(pane_id, str):
        raise ProjectError("Herdr returned a pane without a pane id")
    match = _PANE_NUMBER.search(pane_id)
    if not match:
        raise ProjectError(f"Herdr returned an invalid pane id: {pane_id!r}")
    decoded = 0
    for char in match.group(1):
        decoded = decoded * len(PUBLIC_ID_ALPHABET) + PUBLIC_ID_ALPHABET.index(char) + 1
    return decoded


def _workspace_number(workspace: Mapping[str, object]) -> int:
    number = workspace.get("number")
    if isinstance(number, bool) or not isinstance(number, int):
        raise ProjectError("Herdr returned a workspace without a numeric public number")
    return number


def workspace_roots(client: HerdrClient) -> list[WorkspaceRoot]:
    workspaces = client.workspaces()
    ordered = sorted(
        workspaces,
        key=lambda workspace: (
            _workspace_number(workspace),
            str(workspace.get("workspace_id", "")),
        ),
    )
    roots: list[WorkspaceRoot] = []
    for workspace in ordered:
        workspace_id = workspace.get("workspace_id")
        if not isinstance(workspace_id, str) or not workspace_id:
            raise ProjectError("Herdr returned a workspace without a workspace id")
        worktree = workspace.get("worktree")
        if isinstance(worktree, dict) and "checkout_path" in worktree:
            checkout = worktree["checkout_path"]
            if not isinstance(checkout, str) or not os.path.isabs(checkout):
                raise ProjectError(
                    f"Workspace {workspace_id} has an invalid checkout path"
                )
            roots.append(
                WorkspaceRoot(workspace_id, _workspace_number(workspace), checkout)
            )
            continue
        panes = client.panes(workspace_id)
        if not panes:
            raise ProjectError(f"Workspace {workspace_id} has no root pane")
        # Herdr derives identity from the first tab. Its root may have
        # been replaced after panes in other tabs were created.
        first_tab = panes[0].get("tab_id")
        root_pane = min(
            (p for p in panes if p.get("tab_id") == first_tab),
            key=lambda pane: (
                _pane_number(pane.get("pane_id")),
                str(pane.get("pane_id")),
            ),
        )
        cwd = root_pane.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            raise ProjectError(f"Root pane for workspace {workspace_id} has no cwd")
        roots.append(WorkspaceRoot(workspace_id, _workspace_number(workspace), cwd))
    return roots


def activate_project(selected: Path, client: HerdrClient) -> str:
    """Freshly inspect workspaces, then focus a canonical match or create one."""
    try:
        if not selected.is_dir():
            raise ProjectError(f"Selected project is no longer a directory: {selected}")
        canonical_target = os.path.realpath(selected)
        # All callers share this module, even when selecting via different symlinks.
        with Path(__file__).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for root in workspace_roots(client):
                if os.path.realpath(root.cwd) == canonical_target:
                    client.focus_workspace(root.workspace_id)
                    return "focused"
            client.create_workspace(str(selected))
            return "created"
    except OSError as error:
        raise ProjectError(f"Cannot activate project {selected}: {error}") from error


def _message(text: str, *, error: bool = False) -> None:
    print(text, file=sys.stderr if error else sys.stdout, flush=True)


def wait_for_dismiss() -> None:
    if not sys.stdin.isatty():
        return
    try:
        import termios
        import tty

        fd = sys.stdin.fileno()
        previous = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            os.read(fd, 1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)
    except OSError:
        return


def main() -> int:
    runner = SubprocessRunner()
    try:
        projects = discover_projects(configured_root())
        if not projects:
            _message("No project directories found. Press any key to close.")
            wait_for_dismiss()
            return 0
        selected = pick_project(projects, runner)
        if selected is None:
            return 0
        client = HerdrClient(required_herdr_bin(), runner)
        activate_project(selected, client)
        return 0
    except (ProjectError, HerdrError) as error:
        _message(f"Projects: {error}. Press any key to close.", error=True)
        wait_for_dismiss()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
