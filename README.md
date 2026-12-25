# gcode

A coding agent written in Python. Its layers and names follow [pi](https://github.com/earendil-works/pi). Only the project skeleton exists so far; see the [issues](https://github.com/jimpablo/gcode/issues) for progress.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) first. It gets the right Python version for you. Then run:

```sh
git clone https://github.com/jimpablo/gcode.git
cd gcode
uv sync
uv run gcode --help
```

## Develop

Run every check with one command:

```sh
make check
```

It checks code style (ruff), types (ty), layers (import-linter) and tests (pytest), and stops at the first failure. Every PR runs the same command.

The code has three layers. Each layer may only import the ones below it:

| Layer | What it does |
| --- | --- |
| `coding_agent` | Turns the general agent into a coding product |
| `agent` | Asks the model and runs tools |
| `ai` | Only talks to models |

See [GLOSSARY.md](GLOSSARY.md) for the project's terms (in Chinese).
