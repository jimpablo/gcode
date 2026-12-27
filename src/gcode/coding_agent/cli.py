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
    parser.add_argument("prompt", help="what you want gcode to do")
    parser.add_argument(
        "--model",
        metavar="PROVIDER/MODEL",
        help="a model from models.json (default: the first one listed, or the last "
        "one used with --continue)",
    )
    parser.add_argument(
        "-c",
        "--continue",
        dest="go_on",
        action="store_true",
        help="go on with the last conversation in this folder",
    )
    args = parser.parse_args()

    try:
        # Only this one word is a command. "models?" is a prompt like any other.
        if args.prompt == "models":
            for name in list_models():
                print(name)
            return 0
        cwd = Path.cwd()
        if args.go_on:
            session_manager = SessionManager.continue_last(cwd, "print")
        else:
            session_manager = SessionManager(cwd, "print")
        name = session_manager.last_model if args.model is None else args.model
        model = select_model(name)
        session = AgentSession(model, cwd, session_manager)
        return asyncio.run(run_print_mode(session, args.prompt))
    except (ConfigError, SessionError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
