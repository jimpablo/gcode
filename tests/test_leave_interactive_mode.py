"""Leave gcode while it is busy. Nothing may stay behind."""

import asyncio
import os
import signal
import sys
import threading

import pytest
from conftest import Gcode, OpenTui, provider, read_session
from fake_server import FakeServer
from terminal import LEFT_FULL_SCREEN, Terminal

from gcode.ai.types import Message
from gcode.coding_agent.interactive.conversation import Conversation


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


async def test_leaving_while_a_reply_takes_the_place_of_its_preview(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, removes_text: asyncio.Event
):
    end = threading.Event()
    server.say("I'll", end, " wait", tool_calls=[("bash", {"command": "sleep 60"})])

    # This also raises any error that comes while gcode closes
    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("I'll")
        end.set()
        await removes_text.wait()

    assert read_session(gcode)[-1]["stop_reason"] == "aborted"


async def test_leaving_does_not_wait_until_a_long_conversation_is_drawn(
    open_tui: OpenTui,
    gcode: Gcode,
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
):
    server.say("Hello.")
    gcode.run("Say hi")
    drawn: list[str] = []
    draws = asyncio.Event()
    may_draw = asyncio.Event()
    add_message = Conversation.add_message

    async def add_slowly(self: Conversation, message: Message) -> None:
        drawn.append(message.role)
        draws.set()
        await may_draw.wait()
        await add_message(self, message)

    monkeypatch.setattr(Conversation, "add_message", add_slowly)

    async with open_tui(go_on=True) as tui:
        await draws.wait()
        await tui.press("ctrl+d")
        may_draw.set()
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")

    # Not the reply
    assert drawn == ["user"]
