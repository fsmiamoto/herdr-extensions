"""Throwaway Ctrl+/ experiment. Is it faster to recognize a Space, type its
name, or pick a task by status? Tab cycles views of one frozen snapshot.
Run 'make prototype' to try it without moving focus.
"""

from __future__ import annotations

import curses
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))

from herdr_api import HerdrClient, HerdrError, SubprocessRunner, required_herdr_bin

from attention import picker
from attention.prototype_data import Row, snapshot

VIEWS = ("Spaces", "Search", "Agents")
STATES = {
    "blocked": ("! Blocked", curses.COLOR_RED),
    "done": ("● Done", curses.COLOR_GREEN),
    "working": ("◉ Working", curses.COLOR_YELLOW),
    "idle": ("○ Idle", curses.COLOR_CYAN),
    "unknown": ("·", curses.COLOR_WHITE),
}
KEYS = picker.LABEL_ALPHABET


def results(spaces: list[Row], query: str) -> list[Row]:
    """Rank exact, prefix, substring and ordered letter matches, in that order."""
    ranked = []
    for row in spaces:
        name = row.space.casefold()
        text = f"{name} {row.detail} {row.path}".casefold()
        pos = 0
        for char in query.casefold():
            index = text.find(char, pos)
            if index < 0:
                break
            pos = index + 1
        else:
            q = query.casefold()
            score = (
                name != q,
                not name.startswith(q),
                q not in name,
                q not in text,
                pos,
            )
            ranked.append((score, row))
    return [row for _, row in sorted(ranked, key=lambda pair: pair[0])]


def choose(
    screen: curses.window,
    spaces: list[Row],
    agents: list[Row],
    current: str,
    preference: Path | None,
) -> Row | None:
    curses.raw()
    curses.curs_set(0)
    curses.set_escdelay(35)
    colors = curses.has_colors() and "NO_COLOR" not in os.environ
    if colors:
        curses.use_default_colors()
        for _, color in STATES.values():
            curses.init_pair(color, color, -1)

    bold, dim, reverse = curses.A_BOLD, curses.A_DIM, curses.A_REVERSE
    blue = curses.color_pair(curses.COLOR_CYAN) if colors else bold

    def write(y: int, x: int, text: str, style: int = 0, limit: int = 9999) -> None:
        if 0 <= y < height and 0 <= x < width - 1:
            screen.addstr(y, x, picker._fit(text, min(width - 1 - x, limit)), style)

    default = 0
    if preference and preference.is_file():
        saved = preference.read_text().strip()
        if saved in VIEWS:
            default = VIEWS.index(saved)
    mode, selected, query = default, 0, ""
    pinned = False
    peek = False
    while True:
        height, width = screen.getmaxyx()
        screen.erase()
        search = mode == 1
        rows = agents if mode == 2 else results(spaces, query) if search else spaces
        page = max(1, min(len(KEYS), height - 6))
        start = (selected // page) * page
        x = 1
        for i, name in enumerate(VIEWS):
            write(0, x, f" {name} ", (reverse | bold | blue) if i == mode else dim)
            x += len(name) + 3
        if pinned:
            write(0, x, f"{VIEWS[default]} saved", blue, width - x - 12)
        if width > 45:
            write(0, width - 11, f"{selected + 1 if rows else 0:>3} / {len(rows)}", dim)

        if search:
            write(2, 2, f"› {query}▏", bold | blue)
        else:
            write(
                2,
                2,
                "Jump by letter  ·  / search"
                if mode == 0
                else "Jump by letter  ·  Space preview",
                dim,
            )

        if not rows:
            write(4, 2, "No matches" if search else "No agents detected", dim)
        name_width = min(
            max((picker._cell_width(r.space) for r in rows), default=12),
            max(8, width // 3),
        )
        for index, row in enumerate(rows[start : start + page]):
            y = 3 + index
            chosen = selected == start + index
            write(y, 0, "›" if chosen else " ", blue | bold)
            if not search:
                write(y, 2, f" {KEYS[index]} ", blue | (reverse if chosen else bold))
            state, color = STATES.get(row.state, STATES["unknown"])
            ink = curses.color_pair(color) if colors else bold
            left = 2 if search else 6
            compact = width < 58
            write(y, left, state[0] if compact else state, ink)
            left += 2 if compact else 11
            if row.id == current and not compact:
                write(y, left - 1, "*", bold)
            write(y, left, row.space, bold | (reverse if chosen else 0), name_width)
            write(y, left + name_width + 2, row.detail, 0 if chosen else dim)

        if rows:
            row = rows[selected]
            write(height - 3, 2, f"{row.path}  ·  {row.id}", blue)
            write(height - 2, 2, row.detail)
        if peek and rows:
            # Only read a pane when the user explicitly asks for a preview.
            screen.erase()
            row = rows[selected]
            write(0, 1, f"{row.space}   {row.detail}   {row.id}", bold | blue)
            write(1, 1, row.path, dim)
            output = SubprocessRunner().run(
                [
                    required_herdr_bin(),
                    "agent",
                    "read",
                    row.id,
                    "--source",
                    "visible",
                    "--lines",
                    str(max(1, height - 4)),
                    "--format",
                    "text",
                ]
            )
            lines = output.stdout.decode("utf-8", "replace").splitlines()
            if output.returncode or not lines:
                lines = ["Preview unavailable"]
            for i, line in enumerate(lines[-max(1, height - 4) :]):
                write(3 + i, 1, picker.safe_text(line))
        hint = "Tab view  ↑↓ move  Enter jump  Esc close"
        if preference and width >= 56:
            hint += "  ^S default"
        if width >= 72:
            hint += "   Ctrl+O original"
        if peek:
            hint = "Space back  ↑↓ agent  Enter jump  Esc close"
        write(height - 1, 1, hint, dim)
        screen.refresh()
        key = screen.get_wch()
        if key in ("\x1b", "\x03", "\x04"):
            return None
        pinned = False
        if key == "\x13" and preference:
            preference.write_text(VIEWS[mode] + "\n")
            default, pinned = mode, True
            continue
        if key == "\x0f":
            return Row("", "", "", "", "")
        if key in ("\t", curses.KEY_BTAB) or (not search and key == "/"):
            mode = (
                1 if key == "/" else (mode + (-1 if key == curses.KEY_BTAB else 1)) % 3
            )
            selected, query, peek = 0, "", False
        elif key == " " and mode == 2 and rows:
            peek = not peek
        elif key in (curses.KEY_UP, "\x10", curses.KEY_DOWN, "\x0e"):
            delta = -1 if key in (curses.KEY_UP, "\x10") else 1
            selected = (selected + delta) % max(1, len(rows))
        elif key in (curses.KEY_NPAGE, curses.KEY_PPAGE):
            selected = max(
                0,
                min(
                    len(rows) - 1,
                    selected + (page if key == curses.KEY_NPAGE else -page),
                ),
            )
        elif key in ("\r", "\n", curses.KEY_ENTER) and rows:
            return rows[selected]
        elif search:
            if key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                query = query[:-1]
            elif key == "\x15":
                query = ""
            elif isinstance(key, str) and key.isprintable():
                query += key
            else:
                continue
            selected = 0
        elif (
            not peek
            and isinstance(key, str)
            and key in KEYS[:page]
            and start + KEYS.index(key) < len(rows)
        ):
            return rows[start + KEYS.index(key)]


def run(*, preview: bool = False) -> int:
    try:
        client = HerdrClient(required_herdr_bin(), SubprocessRunner())
        config = os.getenv("HERDR_PLUGIN_CONFIG_DIR")
        preference = Path(config) / "prototype-view" if config and not preview else None
        selected = curses.wrapper(choose, *snapshot(client), preference)
        if selected is None:
            return 0
        if preview:
            print("Preview:", selected.id or "original picker")
        elif not selected.id:
            return picker.main()
        elif selected.tab:
            agent = client.agent(selected.id)
            if (
                agent.get("pane_id") != selected.id
                or agent.get("tab_id") != selected.tab
                or agent.get("workspace_id") != selected.workspace
            ):
                raise HerdrError("Agent moved or closed")
            client.focus_agent(selected.id)
        else:
            client.focus_workspace(selected.id)
        return 0
    except (curses.error, HerdrError, OSError) as exc:
        print(f"Switcher: {exc}. Press any key to close.", flush=True)
        picker.wait_for_dismiss()
        return 1


if __name__ == "__main__":
    raise SystemExit(run(preview=True))
