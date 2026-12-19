# gcode

English | [简体中文](README.zh-CN.md)

gcode is a terminal coding agent: a model works in a loop, calling tools to read, edit and run code until your request is done.

gcode is in early development. The first milestone, a minimal agent loop with read, write, edit and bash tools, is in progress. Today the `gcode` command only prints its help and version.

## Install

gcode needs [uv](https://docs.astral.sh/uv/). uv installs a suitable Python (3.12 or newer) for you.

```sh
uv tool install git+https://github.com/jimpablo/gcode
gcode --help
```

## Develop

```sh
git clone https://github.com/jimpablo/gcode
cd gcode
uv sync
uv run gcode --help
```

`uv sync` creates `.venv` with gcode and its development tools, pinned by `uv.lock`. `uv run` runs a command inside that environment.

CI runs these checks; run them before you push:

```sh
uv run ruff check
uv run ruff format --check
uv run ty check
uv run lint-imports
uv run pytest
```

Tests marked `live` call real model providers and need API keys. They are skipped by default; run them with `uv run pytest -m live`.

Install the git hooks once with [pre-commit](https://pre-commit.com/) (for example `uv tool install pre-commit`), then `pre-commit install`. The hooks lint and format your changes, check spelling, check commit messages against Conventional Commits, and refuse commits on `main`.

## License

[MIT](LICENSE)
