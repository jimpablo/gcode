"""Leave the real gcode while it is busy. Nothing may stay behind."""

import os
import signal
import sys

import pytest
from conftest import Gcode, provider, read_session
from fake_server import FakeServer
from terminal import LEFT_FULL_SCREEN, Terminal


def start_command(terminal: Terminal, gcode: Gcode, server: FakeServer) -> None:
    """Let the model run a command that takes long, and wait until it has started."""
    server.call_tools(("bash", {"command": "echo $$ > pid; sleep 60"}))
    terminal.wait_for("Ask gcode to do something")
    terminal.press("Go\r")
    terminal.wait_for_file(gcode.project / "pid")


def assert_run_was_stopped(gcode: Gcode) -> None:
    """The command is gone, and the Session is complete."""
    with pytest.raises(ProcessLookupError):
        os.killpg(int((gcode.project / "pid").read_text(encoding="utf-8")), 0)
    lines = read_session(gcode)
    assert [line["type"] for line in lines[-3:]] == ["message", "message", "run_end"]
    assert lines[-3]["message"]["role"] == "toolResult"
    assert lines[-1]["stop_reason"] == "aborted"


def test_quit_stops_the_run_first(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    terminal = Terminal(gcode)
    start_command(terminal, gcode, server)

    terminal.press("/quit\r")

    assert terminal.wait_for_exit() == 0
    assert_run_was_stopped(gcode)
    assert "To resume this session:" in terminal.output_after_screen


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_signal_stops_the_run_first(
    gcode: Gcode, server: FakeServer, number: signal.Signals
):
    gcode.write_models({"fake": provider(server, "model")})
    terminal = Terminal(gcode)
    start_command(terminal, gcode, server)

    terminal.process.send_signal(number)

    assert terminal.wait_for_exit() == 128 + number
    assert_run_was_stopped(gcode)
    assert LEFT_FULL_SCREEN in terminal.output
    assert "To resume" not in terminal.output


def test_closed_window_stops_the_run_first(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    terminal = Terminal(gcode)
    start_command(terminal, gcode, server)

    terminal.close()

    # Nobody sees the exit code anymore
    terminal.process.wait(timeout=20)
    assert_run_was_stopped(gcode)


# gcode with a screen that breaks when the user presses Ctrl+O
BUGGY_GCODE = """
import sys
from gcode.coding_agent.cli import main
from gcode.coding_agent.interactive.conversation import Conversation

def break_down(self):
    raise ValueError("a bug in the screen")

Conversation.open_or_close_boxes = break_down
sys.exit(main())
"""


def test_bug_in_the_screen_stops_the_run_first(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    terminal = Terminal(gcode, "-c", BUGGY_GCODE, program=sys.executable)
    start_command(terminal, gcode, server)

    terminal.press("\x0f")

    assert terminal.wait_for_exit() == 1
    assert_run_was_stopped(gcode)
    # The error comes after the full screen, or nobody could read it
    assert "a bug in the screen" in terminal.output_after_screen
    assert "To resume" not in terminal.output


def test_leaving_while_something_is_drawn_is_no_bug(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    terminal = Terminal(gcode)
    terminal.wait_for("Ask gcode to do something")

    # At once, so that gcode leaves before it has drawn the error about /quti
    terminal.press("/quti\r/quit\r")

    assert terminal.wait_for_exit() == 0
    assert "Traceback" not in terminal.output
