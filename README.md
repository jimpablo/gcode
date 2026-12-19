# gcode

English | [简体中文](README.zh-CN.md)

gcode is a terminal coding agent: a model works in a loop, calling tools to read, edit and run code until your request is done.

gcode is in early development. The first milestone, a minimal agent loop with read, write, edit and bash tools, is in progress. Today the `gcode` command only prints its help and version.

## Install

gcode needs [uv](https://docs.astral.sh/uv/). uv installs a suitable Python (3.14 or newer) for you.

```sh
uv tool install git+https://github.com/jimpablo/gcode
gcode --help
```

## Develop

```sh
git clone https://github.com/jimpablo/gcode
cd gcode
uv sync
uv run pre-commit install
uv run gcode --help
```

`uv sync` creates `.venv` with gcode and its development tools, pinned by `uv.lock`. `uv run` runs a command inside that environment.

`uv run pre-commit install` installs the git hooks, run by [pre-commit](https://pre-commit.com/). They lint and format your changes, check spelling, check commit messages against Conventional Commits, and refuse commits on `main`.

Before you push, run the same checks as CI:

```sh
make check
```

`make check` runs `make lint`, then `make test`. The `Makefile` shows what each one runs.

CI also checks each pull request title against Conventional Commits, because a squash merge makes the title the commit title on `main`.

Tests marked `live` call real model providers and need API keys. They are skipped by default; run them with `uv run pytest -m live`.

## License

[MIT](LICENSE)
