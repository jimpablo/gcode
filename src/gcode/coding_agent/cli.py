"""Where the gcode command starts: reads the command-line arguments."""

import argparse
import asyncio
import sys
from pathlib import Path

from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.model_config import ConfigError, select_model
from gcode.coding_agent.print_mode import run_print_mode


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="gcode",
        description="A minimal coding agent for your terminal.",
    )
    parser.add_argument("prompt", help="what you want gcode to do")
    parser.add_argument(
        "--model",
        metavar="PROVIDER/MODEL",
        help="a model from models.json (default: the first one listed)",
    )
    args = parser.parse_args()

    try:
        model = select_model(args.model)
    except ConfigError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    session = AgentSession(model, Path.cwd())
    return asyncio.run(run_print_mode(session, args.prompt))
