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

| Command | What it does |
| --- | --- |
| `gcode` | Opens a conversation |
| `gcode "fix the bug"` | Opens a conversation, and sends this first |
| `gcode -p "fix the bug"` | Does one task, prints the answer, and exits |
| `gcode < task.txt` | Takes the prompt from a file |
| `git diff \| gcode "review this"` | Gives gcode the output of another command, below your prompt |
| `gcode -c` | Goes on with the last conversation in this folder |
| `gcode -r` | Lists the old conversations of this folder, to go on with one |
| `gcode -r af67620e` | Goes on with the conversation that has this ID |
| `gcode --model deepseek/deepseek-flash` | Picks a model |
| `gcode --effort high` | Says how hard the model should think: `low`, `medium`, `high`, `xhigh` or `max` |
| `gcode models` | Lists your models |
| `gcode -v` | Shows the version |
| `gcode -h` | Shows all options |

You can combine most of them, such as `gcode -p -c "now run it"`. The long forms are `--print`, `--continue`, `--resume`, `--version` and `--help`. In a pipe or in `$(...)`, gcode does the same as with `-p`. In a script, always write `-p`: a script that you start in a terminal would open a conversation.

Without `--model`, gcode uses the first model in `models.json`, or with `-c` or `-r` the last model of that conversation.

When you leave a conversation, gcode prints the command that opens it again, such as `gcode --resume af67620e`. `-r` needs the ID when you add a prompt or use `-p`.

Without `--effort`, the provider decides how hard the model thinks. With `-c` or `-r`, the last effort of that conversation counts. Not every model takes every level: if a provider refuses one, gcode shows its error.

gcode reads a file or a pipe to its end before it starts. If a script has nothing for it to read, add `< /dev/null`. Otherwise gcode may wait forever, or take the input of a `while read` loop.

In a conversation, type `/` to see all commands and your Skills. The list gets shorter with every letter. `Enter` takes the picked one at once, and `Tab` only writes it into the input, so that you can add more text. These are the commands:

| Command | What it does |
| --- | --- |
| `/new` | Starts an empty conversation, and reads your rules and Skills again |
| `/resume` | Lists the old conversations of this folder, to go on with one, its model and its effort |
| `/model` | Lists your models, to go on with another one |
| `/effort` | Lists the levels of effort, to go on with another one. `default` lets the provider decide |
| `/quit` | Leaves gcode |
| `/skill:name` | Loads a Skill by hand. You can add more text after it. This also works with `gcode -p` |

`Enter` sends your message, and `Shift+Enter` starts a new line (or `Ctrl+J`, if your terminal does not know `Shift+Enter`). `Esc` or `Ctrl+C` stops gcode while it works. `Ctrl+O` shows the full text of every tool, and hides it again. `Ctrl+D`, or `Ctrl+C` twice, leaves gcode while it waits for you. When you leave, also by closing the window, gcode first stops the command that is running and saves the conversation.

You can also send a message while gcode works, such as "use tabs". It goes in when the current reply and its tools are done. If gcode stops before that, the message comes back into the input.

gcode follows the rules in your project's `AGENTS.md`, or in `CLAUDE.md` if there is no `AGENTS.md`. Rules for all your projects go in `~/.agents/AGENTS.md`.

gcode also uses Skills: put `<folder>/SKILL.md` in `.agents/skills` in your project, or in `~/.agents/skills` for all your projects. To share a Skill that lives somewhere else, link its folder there: `ln -s /path/to/skill ~/.agents/skills/my-skill`.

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
