"""Read-only Herdr snapshot for the Spaces / Agents prototype."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from attention.picker import HerdrClient, safe_text

PRIORITY = ("blocked", "done", "working", "idle", "unknown")


@dataclass
class Row:
    id: str
    space: str
    state: str
    detail: str
    path: str
    tab: str = ""
    workspace: str = ""
    kind: str = ""


def _path(raw: str) -> str:
    if not raw:
        return ""
    path = os.path.realpath(raw)
    home = os.path.realpath(os.path.expanduser("~"))
    if path == home or path.startswith(home + "/"):
        path = "~" + path[len(home) :]
    return safe_text(path)


def _state(item: dict[str, Any]) -> str:
    value = str(item.get("agent_status"))
    return value if value in PRIORITY else "unknown"


def snapshot(client: HerdrClient) -> tuple[list[Row], list[Row], str]:
    data = client._call("api", "snapshot")["snapshot"]
    workspaces = data["workspaces"]
    agents = sorted(data["agents"], key=lambda a: PRIORITY.index(_state(a)))
    # Without Git metadata, use the first pane's cwd in layout order.
    roots: dict[str, str] = {}
    for pane in data["panes"]:
        if pane.get("cwd"):
            roots.setdefault(pane["workspace_id"], pane["cwd"])

    spaces: list[Row] = []
    by_id: dict[str, Row] = {}
    focused = data.get("focused_workspace_id") or ""
    for ws in workspaces:
        wid = ws["workspace_id"]
        tree = ws.get("worktree") or {}
        path = _path(tree.get("checkout_path") or roots.get(wid, ""))
        repo = tree.get("repo_name")
        label = ws.get("label") or os.path.basename(path) or "Space"
        if repo and tree.get("is_linked_worktree"):
            label = f"{repo}/{os.path.basename(path) or label}"
        elif repo and repo != label:
            label = f"{repo} · {label}"
        row = Row(wid, safe_text(label), _state(ws), "Shell", path)
        spaces.append(row)
        by_id[wid] = row

    tasks: list[Row] = []
    grouped: dict[str, list[Row]] = defaultdict(list)
    for agent in agents:
        wid = agent["workspace_id"]
        if wid not in by_id:
            continue
        space = by_id[wid]
        path = _path(agent.get("foreground_cwd") or agent.get("cwd") or "")
        title = (
            agent.get("title")
            or agent.get("name")
            or agent.get("terminal_title_stripped")
        )
        detail = safe_text(title or agent.get("name") or agent.get("agent") or "Agent")
        kind = safe_text(agent.get("agent") or "Agent")
        kind = {"pi": "Pi", "codex": "Codex"}.get(kind, kind)
        detail = detail.removesuffix(f" | {space.space}")
        if detail.startswith("π - "):
            detail = detail[4:]
        if detail in (kind, kind.lower(), space.space, os.path.basename(path)):
            detail = kind
        else:
            detail = f"{kind} · {detail}"
        if path and path != space.path:
            detail = f"{detail}  →  {path}"
        task = Row(
            agent["pane_id"],
            space.space,
            _state(agent),
            detail,
            path or space.path,
            agent["tab_id"],
            wid,
            kind,
        )
        grouped[wid].append(task)
        tasks.append(task)

    names = Counter(s.space for s in spaces)
    paths = Counter(s.path for s in spaces if s.path)
    for ws, space in zip(workspaces, spaces, strict=True):
        members = grouped[space.id]
        if members:
            space.detail = (
                members[0].detail
                if len(members) == 1
                else " · ".join(
                    f"{kind} ×{count}"
                    for kind, count in Counter(m.kind for m in members).items()
                )
            )
            if space.state == "unknown":
                space.state = members[0].state
        if names[space.space] > 1 or paths[space.path] > 1:
            space.detail = f"#{ws['number']} · {space.detail}"

    duplicates = Counter((t.space, t.detail) for t in tasks)
    for task in tasks:
        if duplicates[task.space, task.detail] > 1:
            task.detail += f" · {safe_text(task.id)}"
    return spaces, tasks, focused
