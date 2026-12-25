# gcode

A coding agent written in Python. Its layers and names follow [pi](https://github.com/earendil-works/pi). So far it can answer one question, and read files to do so. It cannot change files or run commands yet; see the [issues](https://github.com/jimpablo/gcode/issues) for progress.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) first. It gets the right Python version for you. Then run:

```sh
git clone https://github.com/jimpablo/gcode.git
cd gcode
uv sync
uv run gcode --help
```

## Use

List your providers and models in `~/.gcode/models.json`:

```json
{
  "providers": {
    "anthropic": {
      "baseUrl": "https://api.anthropic.com",
      "api": "anthropic-messages",
      "apiKey": "$ANTHROPIC_API_KEY",
      "models": [
        { "id": "claude-sonnet-5-6", "maxTokens": 32000 }
      ]
    }
  }
}
```

- `api` is the format the provider speaks. Only `anthropic-messages` works so far, and many providers offer it.
- `apiKey` can be `$NAME`. gcode then reads the key from that environment variable.
- `maxTokens` is the longest reply to ask for. It is optional; the default is 16384.
- To keep the file somewhere else, set `GCODE_HOME` to that folder.

Then ask something:

```sh
uv run gcode "What does README.md say about layers?"
uv run gcode --model anthropic/claude-sonnet-5-6 "Hello"
```

gcode works in the folder you start it from. The model picks the files to read. It can read any file that you can, and what it reads goes to your provider.

gcode uses the first model in the file unless you pass `--model`. It prints only the final answer, when the run is over. Until then the screen stays empty, and it does not show which files the model reads. Errors go to stderr. The exit code is 0 when the run ends normally and 1 when something goes wrong.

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
