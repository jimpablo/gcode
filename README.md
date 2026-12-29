# gcode

A minimal coding agent in Python, modeled on [pi](https://github.com/earendil-works/pi). Tell it what you need, and it reads, writes and edits files and runs commands to get it done.

## Getting started

Install it from source with [uv](https://docs.astral.sh/uv/getting-started/installation/):

```sh
git clone https://github.com/jimpablo/gcode.git
cd gcode
uv tool install --editable .
```

Add a model to `~/.gcode/models.json`. The provider must speak the Anthropic Messages format:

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
    }
  }
}
```

Then set the key: `export DEEPSEEK_API_KEY="your-key"`.

## Use

Start gcode in the directory where you want it to work:

```sh
gcode                                              # open a conversation
gcode --continue                                   # open the last conversation here again
gcode "Change Hi to Hello in hello.py"             # do one task and print the answer
gcode --continue "Now run it"                      # do one more task in the last conversation here
gcode --model deepseek/deepseek-flash "Run tests"  # pick a model
gcode models                                       # list your models
gcode -h                                           # show all options
```

In a conversation, `Enter` sends your message and `Shift+Enter` starts a new line (or `Ctrl+J`, if your terminal does not know `Shift+Enter`). `Esc` or `Ctrl+C` stops gcode while it works, and you can go on talking.

You can also send a message while gcode works, such as "use tabs". Nothing is stopped: the message waits above the input, and goes in when the current reply and its tools are done. If gcode stops before that, the message comes back into the input.

Three commands work while gcode waits for you:

- `/new` starts an empty conversation, so that an old topic does not confuse the model. gcode also reads your rules and Skills again.
- `/resume` lists the old conversations of this folder, with their time and first message. The one you pick looks as it did before, and you go on with it and its model.
- `/model` lists the models in `models.json`. The one you pick goes on with the same conversation.

To leave, type `/quit`. While gcode waits for you, `Ctrl+D` or `Ctrl+C` twice does the same. Before it leaves, also when you just close the window, gcode stops the command that is running and saves the conversation.

Every tool that gcode uses gets a box: green when it worked, red when it failed. `Ctrl+O` opens all boxes to show the full text, and closes them again.

`gcode --continue` opens the last conversation of this folder again. It looks as it did before, with every box, and you can go on where you stopped.

gcode follows the rules in your project's `AGENTS.md`, or in `CLAUDE.md` if there is no `AGENTS.md`. Rules for all your projects go in `~/.agents/AGENTS.md`.

gcode also uses Skills: put `<folder>/SKILL.md` in `.agents/skills` in your project, or in `~/.agents/skills` for all your projects. To share a Skill that lives somewhere else, link its folder there: `ln -s /path/to/skill ~/.agents/skills/my-skill`. To load one by hand, type `/skill:name` (with or without more text), in a conversation or on the command line.

gcode saves every conversation in `~/.gcode/sessions`, as a file that you can open in any editor. The file also holds what the tools read, so look for secrets in it before you share it. When a command prints too much for the model, all of it is kept in a folder beside that file.

**gcode uses the Skills and the rules of a project, and changes files or runs commands, without asking.** Start it only in projects you trust, and try it in a practice folder first.

## Develop

Run every check with one command:

```sh
make check
```

It checks code style (ruff), types (ty), layers (import-linter) and tests (pytest). Every PR runs the same command.

Some tests only pass by luck. To find them, `make repeat` runs the test files that your branch changes ten times. Every PR runs this too.

The code has three layers. Each layer may only import the ones below it:

| Layer | What it does |
| --- | --- |
| `coding_agent` | Turns the general agent into a coding product |
| `agent` | Asks the model and runs tools |
| `ai` | Only talks to models |

See [GLOSSARY.md](GLOSSARY.md) for the project's terms.
