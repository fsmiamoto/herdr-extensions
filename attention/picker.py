#!/usr/bin/env python3
"""Show a stable snapshot of all detected agents and focus an exact pane."""

from __future__ import annotations

import os
import re
import shutil
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
from herdr_api import HerdrClient, HerdrError, SubprocessRunner, required_herdr_bin

LABEL_ALPHABET = "asdfghjklqwertyuiopzxcvbnm1234567890"
_ID_NUMBER = re.compile(r"([0-9]+)$")


class AttentionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Target:
    pane_id: str
    workspace_id: str
    tab_id: str
    agent: str
    title: str
    cwd: str
    workspace: str = ""
    workspace_suffix: str = ""
    worktree: str = ""


@dataclass(frozen=True)
class LabeledTarget:
    label: str
    target: Target


def _required_text(item: Mapping[str, object], key: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value:
        raise AttentionError(f"Herdr returned an agent without {key}")
    return value


def _optional_text(item: Mapping[str, object], *keys: str) -> str:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _id_key(value: str) -> tuple[int, str]:
    match = _ID_NUMBER.search(value)
    return (int(match.group(1)) if match else sys.maxsize, value)


def attention_targets(agents: Iterable[Mapping[str, object]]) -> list[Target]:
    targets: list[Target] = []
    for item in agents:
        targets.append(
            Target(
                pane_id=_required_text(item, "pane_id"),
                workspace_id=_required_text(item, "workspace_id"),
                tab_id=_required_text(item, "tab_id"),
                agent=_optional_text(item, "name", "display_agent", "agent"),
                title=_optional_text(
                    item, "title", "terminal_title_stripped", "terminal_title"
                ),
                cwd=_optional_text(item, "foreground_cwd", "cwd"),
            )
        )
    return sorted(
        targets,
        key=lambda target: (
            _id_key(target.workspace_id),
            _id_key(target.tab_id),
            _id_key(target.pane_id),
            target.pane_id,
        ),
    )


def labels(count: int, alphabet: str = LABEL_ALPHABET) -> list[str]:
    if count < 0:
        raise ValueError("count must not be negative")
    if len(alphabet) < 2 or len(set(alphabet)) != len(alphabet):
        raise ValueError("alphabet must contain at least two unique characters")
    if count == 0:
        return []
    base = len(alphabet)
    width = 1
    capacity = base
    while count > capacity:
        width += 1
        capacity *= base

    encoded: list[str] = []
    for index in range(count):
        value = index
        chars = [alphabet[0]] * width
        for position in range(width - 1, -1, -1):
            chars[position] = alphabet[value % base]
            value //= base
        encoded.append("".join(chars))
    return encoded


def safe_text(value: str) -> str:
    # Includes ESC, C0/C1, newlines, bidi overrides and zero-width format controls.
    return "".join(char if char.isprintable() else "?" for char in value)


def _unique_suffixes(values: Iterable[str]) -> dict[str, str]:
    """Display-only suffixes. Never decode an opaque ID or use a suffix to target."""
    values = list(dict.fromkeys(values))
    clean = {value: safe_text(value) for value in values}
    result = {}
    for index, value in enumerate(values):
        text = clean[value]
        for length in range(1, len(text) + 1):
            suffix = text[-length:]
            if all(
                suffix != clean[other][-length:] for other in values if other != value
            ):
                break
        else:
            # Distinct IDs can become identical after control sanitization.
            suffix = f"{text}#{index + 1}"
        result[value] = suffix
    return result


def labeled_snapshot(
    agents: Iterable[Mapping[str, object]],
    workspaces: Iterable[Mapping[str, object]] = (),
) -> list[LabeledTarget]:
    targets = attention_targets(agents)
    names = {}
    worktree_names = {}
    for item in workspaces:
        workspace_id, label = item.get("workspace_id"), item.get("label")
        metadata = item.get("worktree")
        if isinstance(workspace_id, str) and isinstance(metadata, dict):
            checkout = _optional_text(metadata, "checkout_path")
            if checkout:
                worktree_names[workspace_id] = safe_text(Path(checkout).name)
        if isinstance(workspace_id, str) and isinstance(label, str) and label.strip():
            names[workspace_id] = safe_text(label.strip())
    # One fallback per workspace, even if its agents have different cwd values.
    for target in targets:
        if target.workspace_id not in names and target.cwd:
            basename = Path(target.cwd).name
            if basename:
                names[target.workspace_id] = safe_text(basename)
    for target in targets:
        names.setdefault(target.workspace_id, safe_text(target.workspace_id))
    groups: dict[str, list[str]] = {}
    for workspace_id in dict.fromkeys(target.workspace_id for target in targets):
        groups.setdefault(names[workspace_id], []).append(workspace_id)
    suffixes = {}
    for group in groups.values():
        if len(group) > 1:
            suffixes.update(_unique_suffixes(group))
    targets = [
        replace(
            target,
            workspace=names[target.workspace_id],
            workspace_suffix=suffixes.get(target.workspace_id, ""),
            worktree=worktree_names.get(target.workspace_id, ""),
        )
        for target in targets
    ]
    return [
        LabeledTarget(label, target)
        for label, target in zip(labels(len(targets)), targets, strict=False)
    ]


def _worktree_labels(
    client: HerdrClient,
    workspaces: Iterable[Mapping[str, object]],
    targets: Iterable[Target],
) -> dict[str, str]:
    # Agent-owned IDs only, including when workspace list omits optional metadata.
    workspace_ids = dict.fromkeys(target.workspace_id for target in targets)
    metadata = {}
    for item in workspaces:
        workspace_id, tree = item.get("workspace_id"), item.get("worktree")
        if (
            isinstance(workspace_id, str)
            and workspace_id in workspace_ids
            and isinstance(tree, dict)
        ):
            metadata[workspace_id] = tree

    def repo_keys(workspace_id: str) -> set[tuple[str, str]]:
        tree = metadata.get(workspace_id, {})
        return {
            (field, value)
            for field in ("repo_key", "repo_root")
            if (value := _optional_text(tree, field))
        }

    by_path: dict[str, str] = {}
    by_workspace: dict[str, str] = {}
    source_checkouts: dict[str, str] = {}
    seen_repos: set[tuple[str, str]] = set()
    seen_checkouts: set[str] = set()

    def resolve(workspace_id: str) -> str | None:
        if workspace_id in source_checkouts:
            return by_path.get(source_checkouts[workspace_id], "")
        checkout = _optional_text(metadata.get(workspace_id, {}), "checkout_path")
        if checkout in by_path:
            return by_path[checkout]
        if workspace_id in by_workspace:
            return by_workspace[workspace_id]
        return None

    # Only authoritative metadata/returned IDs establish shared identity, never
    # agent cwd. Unknown workspaces get one lookup each, regardless of pane count.
    ordered = sorted(
        workspace_ids, key=lambda workspace_id: not bool(repo_keys(workspace_id))
    )
    for workspace_id in ordered:
        keys = repo_keys(workspace_id)
        checkout = _optional_text(metadata.get(workspace_id, {}), "checkout_path")
        if (
            resolve(workspace_id) is not None
            or keys & seen_repos
            or checkout in seen_checkouts
        ):
            continue
        seen_repos.update(keys)  # Failed reads are deduplicated too.
        if checkout:
            seen_checkouts.add(checkout)
        try:
            response = client.worktree_list(workspace_id)
        except (HerdrError, OSError):
            continue
        for row in response["worktrees"]:
            # The repository label often just repeats its name. Prefer real branch.
            name = (
                ""
                if row.get("is_detached") is True
                else _optional_text(row, "branch").strip()
            )
            name = safe_text(name or _optional_text(row, "label").strip())
            path, opened = (
                _optional_text(row, "path"),
                _optional_text(row, "open_workspace_id"),
            )
            if path:
                by_path[path] = name
            if opened:
                by_workspace[opened] = name
        source = response.get("source") or {}
        source_id = _optional_text(source, "source_workspace_id")
        if not source_id or source_id == workspace_id:
            seen_repos.update(
                (field, value)
                for field in ("repo_key", "repo_root")
                if (value := _optional_text(source, field))
            )
            source_checkout = _optional_text(source, "source_checkout_path")
            if source_checkout:
                # open_workspace_id can name another workspace on this checkout.
                source_checkouts[workspace_id] = source_checkout
                seen_checkouts.add(source_checkout)

    return {
        workspace_id: resolved_name
        for workspace_id in workspace_ids
        if (resolved_name := resolve(workspace_id))
    }


def fresh_snapshot(client: HerdrClient) -> list[LabeledTarget]:
    agents = client.agents()
    try:
        workspaces = client.workspaces()
    except (HerdrError, OSError):
        # Optional metadata must never turn a valid agent list into an error/empty list.
        workspaces = []
    snapshot = labeled_snapshot(agents, workspaces)
    names = _worktree_labels(client, workspaces, (item.target for item in snapshot))
    return [
        replace(
            item,
            target=replace(
                item.target,
                worktree=names.get(item.target.workspace_id, item.target.worktree),
            ),
        )
        for item in snapshot
    ]


def _clusters(text: str) -> Iterable[tuple[str, int]]:
    """Conservative stdlib cell widths; keep combining/variation marks on their base.

    Ambiguous characters use one cell, as in ordinary Western terminal locales.
    Format controls (including ZWJ) are sanitized before rendering.
    """
    cluster = ""
    width = 0
    for char in text:
        if unicodedata.category(char) in ("Mn", "Me"):
            if cluster:
                cluster += char
                if char == "\ufe0f":
                    width = max(2, width)
            continue
        if cluster:
            yield cluster, width
        cluster = char
        width = (
            2
            if unicodedata.east_asian_width(char) in ("W", "F")
            or "\U0001f1e6" <= char <= "\U0001f1ff"
            else 1
        )
    if cluster:
        yield cluster, width


def _cell_width(text: str) -> int:
    return sum(width for _, width in _clusters(text))


def _clip_cells(text: str, width: int) -> str:
    output = []
    cells = 0
    for cluster, cluster_width in _clusters(text):
        if cells + cluster_width > width:
            break
        output.append(cluster)
        cells += cluster_width
    return "".join(output)


def _fit(text: str, width: int, suffix: str = "") -> str:
    """Ellipsize plain cells, preserving display disambiguators where space permits."""
    if width <= 0:
        return ""
    tail = f" · {suffix}" if suffix else ""
    if _cell_width(text + tail) <= width:
        return text + tail
    if _cell_width(tail) >= width:
        return _clip_cells(suffix, width)
    return _clip_cells(text, width - _cell_width(tail) - 1) + "…" + tail


def _style(text: str, code: str, color: bool) -> str:
    # Styling happens only after clipping, never slice escape sequences.
    return f"\x1b[{code}m{text}\x1b[0m" if color and text else text


def _details(target: Target) -> tuple[str, str]:
    agent = safe_text(target.agent).strip()
    title = safe_text(target.title).strip() or agent or "Agent"
    return title, agent if agent != title else ""


def _workspace_disambiguators(
    snapshot: list[LabeledTarget],
    width: int,
    *,
    narrow: bool = False,
) -> dict[str, str]:
    groups: dict[str, list[str]] = {}
    suffixes = {}
    for item in snapshot:
        target = item.target
        if target.workspace_id in suffixes:
            continue
        suffixes[target.workspace_id] = target.workspace_suffix
        context_width = (
            max(1, (width - 3) // 2) if narrow and target.worktree else width
        )
        fitted = _fit(
            target.workspace or safe_text(target.workspace_id),
            context_width,
            target.workspace_suffix,
        )
        groups.setdefault(fitted, []).append(target.workspace_id)
    for group in groups.values():
        if len(group) > 1:
            suffixes.update(_unique_suffixes(group))
    return suffixes


def _disambiguators(snapshot: list[LabeledTarget], width: int) -> dict[str, str]:
    groups: dict[tuple[str, str, str], list[Target]] = {}
    for item in snapshot:
        title, detail = (_fit(part, width) for part in _details(item.target))
        groups.setdefault((item.target.workspace_id, title, detail), []).append(
            item.target
        )
    result = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        separate_tabs = len({target.tab_id for target in group}) == len(group)
        ids = _unique_suffixes(
            target.tab_id if separate_tabs else target.pane_id for target in group
        )
        for target in group:
            result[target.pane_id] = (
                f"tab {ids[target.tab_id]}"
                if separate_tabs
                else f"pane {ids[target.pane_id]}"
            )
    return result


def render(
    snapshot: Iterable[LabeledTarget], *, width: int = 100, color: bool = False
) -> str:
    snapshot = list(snapshot)
    return paged_render(
        snapshot,
        0,
        max(1, len(snapshot)),
        width,
        color=color,
        height=2 * len(snapshot)
        + 5
        + len({item.target.workspace_id for item in snapshot}),
    )


def _page_size(height: int) -> int:
    return max(1, (height - 5) // 2 if height >= 7 else height // 2)


def paged_render(
    snapshot: list[LabeledTarget],
    page: int,
    page_size: int,
    width: int,
    *,
    height: int | None = None,
    color: bool = False,
) -> str:
    if page_size < 1 or width < 1:
        raise ValueError("page size and width must be positive")
    page_count = max(1, (len(snapshot) + page_size - 1) // page_size)
    page %= page_count
    visible = snapshot[page * page_size : (page + 1) * page_size]
    height = max(1, height if height is not None else 2 * page_size + 5)
    color = color and "NO_COLOR" not in os.environ
    label_width = max((len(item.label) for item in snapshot), default=1)
    # Keep a useful task lane; on extremely narrow terminals move group context below.
    gutter = min(23, width // 3) if width >= label_width + 14 else 0
    lane = width - gutter - 3 if gutter else width
    # Compare what the user can see, not the unabridged source strings.
    detail_width = max(0, lane - label_width - 3)
    disambiguators = _disambiguators(snapshot, detail_width)
    workspace_suffixes = _workspace_disambiguators(
        snapshot, gutter or width, narrow=not gutter
    )
    count = len({item.target.workspace_id for item in snapshot})
    header = f"Agents  {page + 1}/{page_count}  ·  {count} workspaces / {len(snapshot)} agents"
    headings = (
        _clip_cells("WORKSPACE", gutter).ljust(gutter) + " │ AGENT / TASK"
        if gutter
        else "AGENT / TASK"
    )
    # Prefer complete two-line rows to chrome in a short terminal.
    chrome = height >= 2 * len(visible) + 5
    lines = (
        [
            _clip_cells(header, width),
            "",
            _style(_clip_cells(headings, width), "2", color),
            "",
        ]
        if chrome
        else []
    )
    spare = max(0, height - 2 * len(visible) - (5 if chrome else 0))
    previous = None
    for item in visible:
        target = item.target
        group_start = target.workspace_id != previous
        if group_start and previous is not None and spare:
            lines.append(" " * gutter + _style(" │", "2", color) if gutter else "")
            spare -= 1
        workspace = (
            _fit(
                target.workspace or safe_text(target.workspace_id),
                gutter,
                workspace_suffixes[target.workspace_id],
            )
            if group_start and gutter
            else ""
        )
        left = _style(workspace, "1", color) + " " * (gutter - _cell_width(workspace))
        divider = _style(" │ ", "2", color) if gutter else ""
        title, detail = _details(target)
        # At tiny widths lose padding before losing any part of the jump label.
        key = f" {item.label} " if lane >= label_width + 2 else item.label
        key = _clip_cells(key, lane)
        indent = _cell_width(key) + (1 if lane > _cell_width(key) else 0)
        task = _fit(title, lane - indent)
        first = (
            left
            + divider
            + _style(key, "1;36;7", color)
            + (" " if indent > _cell_width(key) else "")
            + task
        )
        tag = disambiguators.get(target.pane_id, "")
        if gutter:
            worktree = _fit(target.worktree, gutter) if group_start else ""
            second = _style(worktree, "2", color) + " " * (
                gutter - _cell_width(worktree)
            )
            second += divider + " " * min(indent, lane)
            second += _style(_fit(detail, lane - indent, tag), "2", color)
        else:
            if group_start:
                context = target.workspace or safe_text(target.workspace_id)
                suffix = workspace_suffixes[target.workspace_id]
                if target.worktree and width >= 5:
                    # Share the context row rather than clipping the worktree away.
                    available = max(0, width - (_cell_width(tag) + 3 if tag else 0))
                    workspace_width = max(1, (available - 3) // 2)
                    context = (
                        _fit(context, workspace_width, suffix)
                        + " / "
                        + _fit(target.worktree, max(0, available - workspace_width - 3))
                    )
                    second = _fit(context, width, tag)
                else:
                    suffix = " · ".join(part for part in (suffix, tag) if part)
                    second = _fit(context, width, suffix)
            else:
                second = _fit(detail, width, tag)
            second = _style(second, "2", color)
        lines.extend((first, second))
        previous = target.workspace_id
    if chrome:
        lines.append(
            _style(
                _clip_cells("label → jump   Tab → page   Esc → cancel", width),
                "2",
                color,
            )
        )
    return "\n".join(lines[:height])


def read_label(
    valid_labels: Iterable[str], read_key: Callable[[], str]
) -> tuple[str | None, str]:
    valid = frozenset(valid_labels)
    if not valid:
        return None, "empty"
    typed = ""
    while True:
        key = read_key()
        if key in ("", "\x1b", "\x03", "\x04"):
            return None, "cancelled" if not typed else "partial"
        if key in ("\x08", "\x7f"):
            typed = typed[:-1]
            continue
        typed += key
        matching = [label for label in valid if label.startswith(typed)]
        if not matching:
            return None, "unknown"
        if typed in valid:
            return typed, "selected"


def select_snapshot(
    snapshot: list[LabeledTarget],
    read_key: Callable[[], str],
    redraw: Callable[[str], None],
    *,
    page_size: int,
    width: int,
    height: int | None = None,
    color: bool = False,
) -> tuple[str | None, str]:
    valid = frozenset(item.label for item in snapshot)
    if not valid:
        return None, "empty"
    page_count = max(1, (len(snapshot) + page_size - 1) // page_size)
    page = 0
    typed = ""
    redraw(paged_render(snapshot, page, page_size, width, height=height, color=color))
    while True:
        key = read_key()
        if key in ("", "\x1b", "\x03", "\x04"):
            return None, "cancelled" if not typed else "partial"
        if key == "\t" and not typed:
            page = (page + 1) % page_count
            redraw(
                paged_render(
                    snapshot, page, page_size, width, height=height, color=color
                )
            )
            continue
        if key in ("\x08", "\x7f"):
            typed = typed[:-1]
            continue
        typed += key
        matching = [label for label in valid if label.startswith(typed)]
        if not matching:
            return None, "unknown"
        if typed in valid:
            return typed, "selected"


def _raw_frame(content: str) -> str:
    return "\x1b[2J\x1b[H" + content.replace("\n", "\r\n") + "\r\n"


def _tty_snapshot_selection(snapshot: list[LabeledTarget]) -> tuple[str | None, str]:
    if not sys.stdin.isatty():
        return None, "not-a-tty"
    import termios
    import tty

    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    try:
        # Popup dimensions, not potentially stale inherited COLUMNS/LINES values.
        size = os.get_terminal_size(sys.stdout.fileno())
    except OSError:
        size = shutil.get_terminal_size((100, 24))
    # Reserve the final CRLF: writing the bottom cell can scroll a raw terminal.
    height = max(1, size.lines - 1)
    page_size = _page_size(height)
    try:
        tty.setraw(fd)

        def read_key() -> str:
            data = os.read(fd, 1)
            return data.decode("ascii", "ignore")

        def redraw(content: str) -> None:
            # Raw mode disables ONLCR, so every rendered LF needs an explicit CR.
            sys.stdout.write(_raw_frame(content))
            sys.stdout.flush()

        return select_snapshot(
            snapshot,
            read_key,
            redraw,
            page_size=page_size,
            width=size.columns,
            height=height,
            color=sys.stdout.isatty() and os.environ.get("TERM") != "dumb",
        )
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def focus_if_unchanged(selected: Target, client: HerdrClient) -> bool:
    current = client.agent(selected.pane_id)
    identity = (
        current.get("pane_id"),
        current.get("workspace_id"),
        current.get("tab_id"),
    )
    expected = (selected.pane_id, selected.workspace_id, selected.tab_id)
    if identity != expected:
        return False
    client.focus_agent(selected.pane_id)
    return True


def wait_for_dismiss() -> None:
    if not sys.stdin.isatty():
        return
    import termios
    import tty

    try:
        fd = sys.stdin.fileno()
        previous = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            os.read(fd, 1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, previous)
    except (OSError, termios.error):
        return


def main() -> int:
    runner = SubprocessRunner()
    try:
        client = HerdrClient(required_herdr_bin(), runner)
        snapshot = fresh_snapshot(client)
        if not snapshot:
            print("No detected agents. Press any key to close.", flush=True)
            wait_for_dismiss()
            return 0
        label, outcome = _tty_snapshot_selection(snapshot)
        if label is None:
            if outcome not in ("cancelled",):
                print(f"No jump: {outcome}.", file=sys.stderr, flush=True)
            return 0
        selected = next(item.target for item in snapshot if item.label == label)
        if not focus_if_unchanged(selected, client):
            print(
                "No jump: the selected agent moved or disappeared.",
                file=sys.stderr,
                flush=True,
            )
            wait_for_dismiss()
            return 0
        return 0
    except (AttentionError, HerdrError, OSError) as error:
        print(
            f"Attention: {error}. Press any key to close.", file=sys.stderr, flush=True
        )
        wait_for_dismiss()
        return 1


if __name__ == "__main__":
    # Temporary Ctrl+/ experiment. Ctrl+O still runs the original picker.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from attention.prototype import run

    raise SystemExit(run())
