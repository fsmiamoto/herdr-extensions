# herdr-extensions

My personal [Herdr](https://github.com/herdrdev/herdr) plugins.

- **Projects** — fuzzy-pick a directory under `~/Code`, focus or create its workspace.
- **Attention** — jump to any running agent's pane by typing a one-key label.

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
- Attention: type the label to jump; Tab pages; Esc cancels.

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
