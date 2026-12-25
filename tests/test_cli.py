"""Run the real gcode command like a user does, and check what the user sees."""

from conftest import Gcode


def test_help_shows_usage(gcode: Gcode):
    result = gcode.run("--help")

    assert result.returncode == 0
    assert "usage: gcode" in result.stdout
