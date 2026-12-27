"""Where the gcode command starts: reads the command-line arguments."""

import argparse
import asyncio
import sys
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
        help="what you want gcode to do (default: open a conversation)",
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
    args = parser.parse_args()
    interactive = args.prompt is None
    if args.go_on and interactive:
        parser.error("--continue needs a prompt")

    try:
        # Only this one word is a command. "models?" is a prompt like any other.
        if args.prompt == "models":
            for name in list_models():
                print(name)
            return 0
        # Textual reads the keys from stdin, and draws on stderr
        streams = (sys.stdin, sys.stdout, sys.stderr)
        # A stream that the shell has closed is None
        if interactive and not all(stream and stream.isatty() for stream in streams):
            print("Error: Without a prompt, gcode needs a terminal", file=sys.stderr)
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

            return asyncio.run(run_interactive_mode(session, cwd))
        return asyncio.run(run_print_mode(session, args.prompt))
    except (ConfigError, SessionError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
