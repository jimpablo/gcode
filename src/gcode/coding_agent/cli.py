"""gcode 命令的入口：解析命令行参数。"""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="gcode",
        description="A minimal coding agent for your terminal.",
    )
    parser.parse_args()
