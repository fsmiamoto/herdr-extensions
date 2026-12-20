# herdr-extensions

My personal [Herdr](https://github.com/herdrdev/herdr) plugins.

- **Projects** — fuzzy-pick a directory under `~/Code`, focus or create its workspace.
- **Attention** — try three ways to switch between open spaces and agents.

## Requirements

Herdr 0.9.1+, Python 3.11+, macOS/Linux. Projects also needs `fzf` 0.60+.

## Install

```sh
git clone https://github.com/fsmiamoto/herdr-extensions
cd herdr-extensions
herdr plugin link "$(pwd)/projects" --enabled
herdr plugin link "$(pwd)/attention" --enabled
```

Keep the whole repo in place — both plugins import from `shared/`.

Bindings, in your Herdr config:

```toml
[[keys.command]]
key = "prefix+f"
type = "plugin_action"
command = "local.projects.open"

[[keys.command]]
key = "ctrl+/"
type = "plugin_action"
command = "local.attention.open"
```

Then `herdr server reload-config`. (If using `ctrl+/`, drop it from the built-in `goto` keys.)

## Config

Projects root, in order: `HERDR_PROJECTS_ROOT` env, one line in
`$(herdr plugin config-dir local.projects)/root`, else `~/Code`.

Set `NO_COLOR` to disable Attention colors.

## Controls

- Projects: fzf — type, Enter, Esc.
- Attention (local prototype): Tab switches views. Esc cancels, Ctrl+S saves
  the starting view in the plugin config directory, Ctrl+O opens the original picker.
  - Spaces shows every open space in sidebar order. Type a letter to focus it.
  - Search filters spaces as you type. Use ↑/↓ and Enter. Press / from either other view.
  - Agents puts blocked and done agents first. Type a letter to jump, or press
    Space to preview the selected agent's visible terminal and ↑/↓ to compare.
  - The list refreshes each time you open it. Repeated directories stay accessible
    by space number. The switcher never creates or closes a space.

Run `make prototype` inside Herdr for a preview without changing focus or saving preferences.

## Development

```sh
make setup   # uv sync
make check   # ruff + mypy + tests
make format
```

Details in [docs/architecture.md](docs/architecture.md) and [docs/testing.md](docs/testing.md).

## Uninstall

```sh
herdr plugin unlink local.projects
herdr plugin unlink local.attention
```

MIT.
