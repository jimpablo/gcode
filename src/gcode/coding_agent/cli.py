"""Where the gcode command starts: reads the command-line arguments."""

import argparse
import asyncio
import errno
import shutil
import sys
import textwrap
from importlib.metadata import version
from pathlib import Path

from gcode.ai.types import EFFORTS
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.model_config import ConfigError, list_models, select_model
from gcode.coding_agent.print_mode import run_print_mode
from gcode.coding_agent.session_manager import (
    SessionError,
    SessionManager,
    list_sessions,
)

USAGE = "Usage: gcode [options] [command] [prompt]\n"

DESCRIPTION = (
    "gcode - starts an interactive session by default, "
    "use -p/--print for non-interactive output"
)

# One short line for each option. The details are in the README.
ARGUMENTS = """\
Arguments:
  prompt             Your prompt

Options:
  -p, --print        Print response and exit (useful for pipes)
  -c, --continue     Continue the most recent conversation in this folder
  -r, --resume [id]  Resume a conversation by ID, or pick one from a list
  --model <model>    Model for the current session (see "gcode models")
  --effort <level>   Effort level (low, medium, high, xhigh, max)
  -v, --version      Output the version number
  -h, --help         Display help

Commands:
  models             List your models
"""


class _Parser(argparse.ArgumentParser):
    """Reads the arguments as usual, but shows our own help."""

    def format_usage(self) -> str:
        return USAGE

    def format_help(self) -> str:
        # Only this sentence can be too long for one line
        columns = shutil.get_terminal_size().columns
        description = textwrap.fill(DESCRIPTION, columns, break_on_hyphens=False)
        return f"{USAGE}\n{description}\n\n{ARGUMENTS}"


def main() -> int:
    parser = _Parser(prog="gcode", color=False)
    parser.add_argument("prompt", nargs="?")
    parser.add_argument("-p", "--print", dest="print_mode", action="store_true")
    old_session = parser.add_mutually_exclusive_group()
    old_session.add_argument("-c", "--continue", dest="go_on", action="store_true")
    # Without an ID it is True. An empty text is a wrong ID, such as from a script.
    old_session.add_argument("-r", "--resume", nargs="?", const=True)
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=EFFORTS)
    parser.add_argument(
        "-v", "--version", action="version", version=f"gcode {version('gcode')}"
    )
    args = parser.parse_args()

    # Textual reads the keys from stdin, and draws on stderr. Whoever takes stdout, such
    # as $(gcode "..."), wants only the answer.
    streams = (sys.stdin, sys.stdout, sys.stderr)
    # A stream that the shell has closed is None
    in_terminal = all(stream and stream.isatty() for stream in streams)
    interactive = in_terminal and not args.print_mode

    opens_list = args.resume is True
    if opens_list and (args.prompt is not None or not interactive):
        parser.error("-r needs an ID with -p, with a prompt, or without a terminal")

    try:
        # Only this one word is a command. "models?" is a prompt like any other.
        if args.prompt == "models" and not args.print_mode:
            for name in list_models():
                print(name)
            return 0
        # A blank prompt is a mistake, such as an empty variable in a script
        blank = args.prompt is not None and not args.prompt.strip()
        text = "" if blank else _read_stdin()
        # The prompt comes first: /skill:name only counts at the start of a message
        prompt = "\n\n".join(part for part in (args.prompt, text) if part)
        # Only a conversation can start without a prompt
        if blank or not (prompt or interactive):
            print(
                "Error: There is no prompt. "
                'To open a conversation, run "gcode" in a terminal',
                file=sys.stderr,
            )
            return 1
        cwd = Path.cwd()
        if opens_list:
            # Without an old conversation, this is an error before the screen opens
            list_sessions(cwd)
            # A new conversation that begins as if the user typed this
            prompt = "/resume"
        mode = "interactive" if interactive else "print"
        if args.go_on:
            session_manager = SessionManager.continue_last(cwd, mode)
        elif isinstance(args.resume, str):
            session_manager = SessionManager.continue_by_id(args.resume, cwd, mode)
        else:
            session_manager = SessionManager(cwd, mode)
        name = session_manager.last_model if args.model is None else args.model
        model = select_model(name)
        effort = args.effort or session_manager.last_effort
        session = AgentSession(model, effort, cwd, session_manager)
        if interactive:
            # Loaded only here, so that Print Mode starts as fast as before
            from gcode.coding_agent.interactive.interactive_mode import (
                run_interactive_mode,
            )

            return asyncio.run(
                run_interactive_mode(
                    session,
                    cwd,
                    prompt or None,
                    keeps_model=args.model is not None,
                    keeps_effort=args.effort is not None,
                )
            )
        return asyncio.run(run_print_mode(session, prompt))
    except (ConfigError, SessionError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        # Ctrl+C while gcode waits for the text. Later, the two modes handle it.
        return 130


def _read_stdin() -> str:
    """Wait for all the text from a file or another command. A terminal has none."""
    if not sys.stdin or sys.stdin.isatty():
        return ""
    try:
        data = sys.stdin.buffer.read()
    except OSError as error:
        # On Linux, nohup leaves a stdin that is only open for writing
        if error.errno == errno.EBADF:
            return ""
        raise
    # Bad bytes are replaced, or every later request of the Session would fail. "sig"
    # removes the invisible mark that some editors put at the start of a file.
    return data.decode("utf-8-sig", errors="replace").strip()
