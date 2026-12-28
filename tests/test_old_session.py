"""Open an old Session in the TUI. The fake server plays the model."""

import asyncio
import os
import signal

import pytest
from conftest import Gcode, OpenTui, wait_for_text
from fake_server import FakeServer

from gcode.ai.types import Message
from gcode.coding_agent.interactive.conversation import Conversation


async def test_old_session_looks_as_it_did_when_it_happened(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, waits: list[float]
):
    (gcode.project / "calc.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    edits = [{"oldText": "x = 1\n", "newText": "x = 3\n"}]
    server.say(
        "I will **count** first:\n\n- up\n- down",
        thinking="How?",
        signature="signed",
        tool_calls=[
            ("bash", {"command": "sleep 0.2; seq 1 17"}),
            ("bash", {"command": "echo FAILED test_add; exit 3"}),
            ("edit", {"path": "calc.py", "edits": edits}),
        ],
    )
    server.say("Let me", tool_calls=[("bash", {"command": "ls"})], error="overloaded")
    server.say("Done.")
    server.say("This is too lo", stop_reason="max_tokens")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        await tui.send("Tell me\nmore")
        await tui.wait_for("raise maxTokens")
        await tui.wait_for_end()
        picture = tui.picture
        # All of it fits on the screen
        assert tui.talk[0] == "> Go"

    async with open_tui(go_on=True) as tui:
        await tui.wait_for("raise maxTokens")
        await tui.wait_until(
            lambda: tui.picture == picture, "Something looks different"
        )


async def test_tool_that_was_interrupted_by_a_kill_has_a_red_box(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    started = gcode.project / "started"
    server.call_tools(
        ("bash", {"command": "echo one"}),
        # A kill leaves the command alone. With `exec` it has only this one process.
        ("bash", {"command": "echo $$ > started; exec sleep 60"}),
        ("write", {"path": "three.txt", "content": "Hi"}),
    )
    process = gcode.start("Do three things")
    wait_for_text(started)
    process.kill()
    process.communicate(timeout=20)
    os.kill(int(started.read_text(encoding="utf-8")), signal.SIGKILL)
    server.say("I'll look at it.")

    for _ in range(2):
        async with open_tui(go_on=True) as tui:
            await tui.wait_for("three.txt")
            await tui.wait_until(
                lambda: tui.color_behind("three.txt") == "red", "The box is not red"
            )
            interrupted = "Interrupted. It may have partly run."
            talk = [line for line in tui.talk if not line.startswith("Took")]
            assert talk[:7] == [
                "> Do three things",
                "$ echo one",
                "one",
                "$ echo $$ > started; exec sleep 60",
                interrupted,
                "write three.txt",
                interrupted,
            ]
            assert tui.color_behind("$ echo one") == "green"
            assert tui.color_behind("$ echo $$") == "red"
            # The second time, the conversation has gone on below the boxes
            if len(talk) == 7:
                await tui.send("Go on")
            await tui.wait_for("I'll look at it.")
            await tui.wait_for_end()


async def test_ctrl_o_opens_and_closes_old_boxes(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.call_tools(("bash", {"command": "seq -f 'part %g' 1 7"}))
    server.say("Done.")
    gcode.run("Go")

    async with open_tui(go_on=True) as tui:
        await tui.wait_for("Done.")
        closed = tui.talk
        assert "part 1" not in closed
        await tui.press("ctrl+o")
        await tui.wait_for("part 1")
        await tui.press("ctrl+o")
        await tui.wait_until(lambda: tui.talk == closed, "The box is not closed")


async def test_message_that_comes_before_all_is_drawn_is_drawn_once(
    open_tui: OpenTui,
    gcode: Gcode,
    server: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
):
    server.say("Hello.")
    gcode.run("Say hi")
    server.say("Bye.")
    go_on = asyncio.Event()
    add_message = Conversation.add_message

    async def add_slowly(self: Conversation, message: Message) -> None:
        await go_on.wait()
        await add_message(self, message)

    monkeypatch.setattr(Conversation, "add_message", add_slowly)

    async with open_tui(go_on=True) as tui:
        await tui.send("Say bye")
        await tui.wait_until(lambda: len(server.requests) == 2, "Nothing was sent")
        await tui.wait_for_end()
        go_on.set()
        await tui.wait_for("Bye.")
        assert tui.talk == ["> Say hi", "Hello.", "> Say bye", "Bye."]
