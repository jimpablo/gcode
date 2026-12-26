# gcode

A coding agent written in Python. Its layers and names follow [pi](https://github.com/earendil-works/pi). So far it can carry out one request. To do so, it reads, writes and edits files, and runs commands. See the [issues](https://github.com/jimpablo/gcode/issues) for progress.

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
- `maxTokens` is the longest reply to ask for. It is optional; the default is 16384. Raise it when gcode says that an answer was cut off.
- To keep the file somewhere else, set `GCODE_HOME` to that folder.

Then ask for something:

```sh
uv run gcode "What does README.md say about layers?"
uv run gcode "Change Hi to Hello in hello.py"
uv run gcode "Run the tests and tell me what is wrong"
uv run gcode --model anthropic/claude-sonnet-5-6 "Hello"
```

gcode works in the folder you start it from. The model picks the files to read and change, and the commands to run. It can read any file that you can. What it reads, and what the commands print, goes to your provider.

**gcode does not ask before it changes a file or runs a command.** It can do anything that you can do in a terminal, also outside the folder: delete files, install programs, or send data over the network. Try it in a practice folder first, where nothing can get lost.

Commands run in bash, and have no time limit unless the model sets one. Output is cut to the last 2000 lines or 50KB. The full output then stays in your temp folder, in a file called `gcode-bash-….log`.

gcode uses the first model in the file unless you pass `--model`. To see the names you can pass, run:

```sh
uv run gcode models
```

It prints one model per line, like `anthropic/claude-sonnet-5-6`. It only reads the file and does not contact any provider.

gcode prints only the final answer, when the run is over. Until then the screen stays empty, and it does not show which files the model changes or which commands it runs. Errors go to stderr. The exit code is 0 when the run ends normally and 1 when something goes wrong.

Press Ctrl+C to stop gcode. It then also stops the command that is running, with the programs the command has started. Press Ctrl+C again to exit without waiting for that. The exit code is 130 after Ctrl+C, 143 when another program ends gcode (SIGTERM), and 129 when the terminal window is closed (SIGHUP).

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
