# gcode

A coding agent written in Python. Its layers and names follow [pi](https://github.com/earendil-works/pi). So far it can carry out one request. To do so, it reads, writes and edits files, and runs commands. See the [issues](https://github.com/jimpablo/gcode/issues) for progress.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) first. It gets the right Python version for you. Then run:

```sh
git clone https://github.com/jimpablo/gcode.git
cd gcode
uv tool install --editable .
gcode --help
```

Now `gcode` works in any folder. If your terminal cannot find it, run `uv tool update-shell` and open a new terminal. Keep the `gcode` folder: the command runs the code in it.

## Set up a model

You need an API key from at least one provider. List your providers and models in `~/.gcode/models.json`. To create the file, or to change it later:

```sh
mkdir -p ~/.gcode
nano ~/.gcode/models.json
```

Here is an example with two providers:

```json
{
  "providers": {
    "deepseek": {
      "baseUrl": "https://api.deepseek.com/anthropic",
      "api": "anthropic-messages",
      "apiKey": "$DEEPSEEK_API_KEY",
      "models": [
        { "id": "deepseek-flash", "maxTokens": 128000 }
      ]
    },
    "zhipu": {
      "baseUrl": "https://open.bigmodel.cn/api/anthropic",
      "api": "anthropic-messages",
      "apiKey": "$ZHIPU_API_KEY",
      "models": [
        { "id": "glm-5.4", "maxTokens": 128000 },
        { "id": "glm-5.3-flash", "maxTokens": 128000 }
      ]
    }
  }
}
```

Keep only the providers you have a key for. You choose the provider names yourself, and one provider can list several models.

- `api` is the format the provider speaks. Only `anthropic-messages` works so far, and many providers offer it.
- `apiKey` can be `$NAME`. gcode then reads the key from that environment variable.
- `maxTokens` is the longest reply to ask for. It is optional; the default is 16384. Raise it when gcode says that an answer was cut off.
- To keep the file somewhere else, set `GCODE_HOME` to that folder.

These providers and models have been tried with gcode:

| Provider | `baseUrl` | Model `id` |
| --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/anthropic` | `deepseek-flash` |
| Zhipu | `https://open.bigmodel.cn/api/anthropic` | `glm-5.4`, `glm-5.3-flash` |
| StepFun Step Plan (China) | `https://api.stepfun.com/step_plan` | `step-5`, `deepseek-v4.1-flash` |
| Vercel AI Gateway | `https://ai-gateway.vercel.sh` | `deepseek/deepseek-v4.1-flash-1214` |

Anthropic's own API (`https://api.anthropic.com`) speaks the same format, but has not been tried yet.

Then put the key in the environment variable that `apiKey` names:

```sh
export DEEPSEEK_API_KEY="your-key"
```

This lasts until you close the terminal. To keep it, add the line to your shell's startup file, such as `~/.zshrc`. If your keys are in a `.env` file, this loads all of them: `set -a; source path/to/.env; set +a`.

Check that gcode finds your models:

```sh
gcode models
```

It prints one model per line, like `deepseek/deepseek-flash`. These are the names that `--model` takes. The command only reads the file. It does not contact any provider or check your key.

## Use

**gcode does not ask before it changes a file or runs a command.** It can do anything that you can do in a terminal, also outside the folder: delete files, install programs, or send data over the network. So try it in a practice folder first, where nothing can get lost:

```sh
mkdir ~/gcode-practice
cd ~/gcode-practice
git init
echo 'print("Hi")' > hello.py
git add hello.py
git commit -m "start"

gcode "Change Hi to Hello in hello.py, then run it and tell me what it prints"
git diff
```

`git diff` shows what gcode changed. Some more examples:

```sh
gcode "What does README.md say about layers?"
gcode "Run the tests and tell me what is wrong"
gcode --model deepseek/deepseek-flash "Hello"
```

gcode uses the first model in the file unless you pass `--model`.

gcode works in the folder you start it from. The model picks the files to read and change, and the commands to run. It can read any file that you can. What it reads, and what the commands print, goes to your provider.

Commands run in bash, and have no time limit unless the model sets one. Output is cut to the last 2000 lines or 50KB. The full output then stays in your temp folder, in a file called `gcode-bash-….log`.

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
