"""Send messages during a Run in the TUI. The fake server plays the model."""

import os
import threading

import pytest
from conftest import Gcode, OpenTui, asked, read_session, session_path
from fake_server import FakeServer

# Runs until the test writes the file "go"
WAIT_FOR_GO = "echo started; while [ ! -e go ]; do sleep 0.01; done; echo finished"


async def test_message_goes_in_after_the_turn(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.call_tools(("bash", {"command": WAIT_FOR_GO}))
    server.say("With tabs now.")

    async with open_tui() as tui:
        await tui.send("Fix it")
        await tui.wait_for("Running bash... ")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')
        assert "> use tabs" not in tui.screen
        # The command still runs, and the model has not been asked again
        assert "Running bash... " in tui.screen
        assert len(server.requests) == 1

        (gcode.project / "go").touch()
        await tui.wait_for("With tabs now.")
        await tui.wait_for_end()
        assert "Waiting:" not in tui.screen
        you, *box, steering, answer = tui.talk
        assert (you, steering, answer) == ("> Fix it", "> use tabs", "With tabs now.")
        assert "finished" in box

    result, steering_message = server.requests[1].body["messages"][-2:]
    assert result["content"][0]["type"] == "tool_result"
    assert "finished" in result["content"][0]["content"]
    assert steering_message == {"role": "user", "content": "use tabs"}


@pytest.mark.parametrize("activity", ["Working", "Running bash"])
async def test_waiting_messages_come_back_when_the_run_is_stopped(
    open_tui: OpenTui, server: FakeServer, activity: str
):
    never_sent = threading.Event()
    if activity == "Working":
        server.say("Hel", never_sent, "lo")
    else:
        server.call_tools(("bash", {"command": WAIT_FOR_GO}))
    server.say("I see.")

    async with open_tui() as tui:
        await tui.send("Fix it")
        await tui.wait_for(f"{activity}... ")
        await tui.send("use tabs")
        await tui.send("and\nno spaces")
        await tui.paste("typing")
        await tui.press("escape")
        await tui.wait_for("Stopped.")
        await tui.wait_for_end()
        await tui.wait_until(
            lambda: "Waiting:" not in tui.screen, "The messages still wait"
        )
        assert "> use tabs" not in tui.screen
        # The user can go on typing at the same place
        await tui.type("!")
        await tui.press("enter")
        await tui.wait_for("I see.")
    never_sent.set()

    assert asked(server) == ["Fix it", "use tabs\n\nand\nno spaces\n\ntyping!"]


async def test_waiting_message_comes_back_when_the_run_fails(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.call_tools(("bash", {"command": WAIT_FOR_GO}))
    server.fail(401, "wrong key")
    server.say("Now it works.")

    async with open_tui() as tui:
        await tui.send("Fix it")
        await tui.wait_for("Running bash... ")
        await tui.send("first")
        await tui.send("second")
        await tui.wait_for('Waiting: "second"')
        (gcode.project / "go").touch()
        await tui.wait_for("wrong key")
        await tui.wait_for_end()
        await tui.press("enter")
        await tui.wait_for("Now it works.")
        await tui.wait_for_end()
        assert "Waiting:" not in tui.screen

    assert asked(server) == ["Fix it", "first", "second"]


async def test_waiting_message_comes_back_when_the_session_cannot_be_written(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    end = threading.Event()
    server.say("Hel", end, "lo")
    server.say("Now it works.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')
        session_path(gcode).chmod(0o400)
        end.set()
        await tui.wait_for("Error: Cannot save the Session")
        await tui.wait_for_end()
        await tui.wait_until(
            lambda: "Waiting:" not in tui.screen, "The message still waits"
        )
        session_path(gcode).chmod(0o600)
        await tui.press("enter")
        await tui.wait_for("Now it works.")

    assert asked(server)[-1] == "use tabs"


async def test_message_in_the_last_turn_keeps_the_run_going(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    end = threading.Event()
    server.say("Hel", end, "lo")
    server.say("With tabs now.")

    async with open_tui() as tui:
        await tui.send("Fix it")
        await tui.wait_for("Hel")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')
        end.set()
        await tui.wait_for("With tabs now.")
        await tui.wait_for_end()
        assert tui.talk == ["> Fix it", "Hello", "> use tabs", "With tabs now."]

    # One Run, and the message is like any other
    lines = read_session(gcode)
    assert [line["type"] for line in lines] == [
        "session",
        "run_start",
        "context",
        *["message"] * 4,
        "run_end",
    ]
    assert lines[5]["message"] == {"role": "user", "content": "use tabs"}

    server.say("Bye.")
    result = gcode.run("--continue", "Thanks")
    assert result.stdout == "Bye.\n"
    assert asked(server) == ["Fix it", "use tabs", "Thanks"]


async def test_each_waiting_message_has_one_line(open_tui: OpenTui, server: FakeServer):
    never_sent = threading.Event()
    server.say("Hel", never_sent)

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send("one [/bold]\n\x1b[2Jtwo")
        await tui.send("long " * 100)
        await tui.wait_for('Waiting: "long long')
        waiting = [line for line in tui.lines if "Waiting:" in line]
        assert waiting[0].strip() == 'Waiting: "one [/bold] two"'
        assert waiting[1].endswith("…")
        assert len(waiting) == 2
        assert tui.is_all_text
    never_sent.set()


async def test_leaving_waits_for_the_run_that_a_message_has_joined(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.call_tools(("bash", {"command": "echo $$ > pid; sleep 60"}))

    async with open_tui() as tui:
        await tui.send("Fix it")
        await tui.wait_until((gcode.project / "pid").exists, "No command runs")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')

    # As soon as gcode has left, the command is gone, and the Session is complete
    with pytest.raises(ProcessLookupError):
        os.killpg(int((gcode.project / "pid").read_text(encoding="utf-8")), 0)
    assert [line["type"] for line in read_session(gcode)] == [
        "session",
        "run_start",
        "context",
        # The prompt, the Tool Call, its Tool Result, and the reply that was stopped
        *["message"] * 4,
        "run_end",
    ]
