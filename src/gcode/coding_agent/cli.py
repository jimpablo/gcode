"""Where the gcode command starts: reads the command-line arguments."""

import argparse
import asyncio
import errno
import sys
from importlib.metadata import version
from pathlib import Path

from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.model_config import ConfigError, list_models, select_model
from gcode.coding_agent.print_mode import run_print_mode
from gcode.coding_agent.session_manager import SessionError, SessionManager


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="gcode",
        description="A minimal coding agent for your terminal.",
        epilog='To see which models you can choose, run "gcode models".',
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        help="what you want gcode to do (default: open a conversation). "
        "Text from a file or a pipe goes below it, or is the prompt itself",
    )
    parser.add_argument(
        "-p",
        "--print",
        dest="print_mode",
        action="store_true",
        help="do one task, print the answer, and exit "
        "(gcode also does this without a terminal, such as in a pipe)",
    )
    parser.add_argument(
        "--model",
        metavar="PROVIDER/MODEL",
        help="a model from models.json (default: the first one listed; "
        "with --continue, the last one used)",
    )
    parser.add_argument(
        "-c",
        "--continue",
        dest="go_on",
        action="store_true",
        help="go on with the last conversation in this folder",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"gcode {version('gcode')}",
        help="show the version of gcode and exit",
    )
    args = parser.parse_args()

    # Textual reads the keys from stdin, and draws on stderr. Whoever takes stdout, such
    # as $(gcode "..."), wants only the answer.
    streams = (sys.stdin, sys.stdout, sys.stderr)
    # A stream that the shell has closed is None
    in_terminal = all(stream and stream.isatty() for stream in streams)
    interactive = in_terminal and not args.print_mode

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
        mode = "interactive" if interactive else "print"
        if args.go_on:
            session_manager = SessionManager.continue_last(cwd, mode)
        else:
            session_manager = SessionManager(cwd, mode)
        name = session_manager.last_model if args.model is None else args.model
        model = select_model(name)
        session = AgentSession(model, cwd, session_manager)
        if interactive:
            # Loaded only here, so that Print Mode starts as fast as before
            from gcode.coding_agent.interactive.interactive_mode import (
                run_interactive_mode,
            )

            return asyncio.run(run_interactive_mode(session, cwd, prompt or None))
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
