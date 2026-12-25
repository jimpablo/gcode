"""Where the gcode command starts: reads the command-line arguments."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="gcode",
        description="A minimal coding agent for your terminal.",
    )
    parser.parse_args()
