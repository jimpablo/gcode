"""Type commands such as /quit in the TUI. The fake server plays the model."""

import pytest
from conftest import OpenTui
from fake_server import FakeServer


async def test_quit_leaves_gcode(open_tui: OpenTui, server: FakeServer):
    async with open_tui() as tui:
        await tui.send("/quit")
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")

    assert server.requests == []


@pytest.mark.parametrize("text", ["/qiut", "/", "/Users"])
async def test_unknown_command_says_which_ones_there_are(
    open_tui: OpenTui, server: FakeServer, text: str
):
    async with open_tui() as tui:
        await tui.send(text)
        await tui.wait_for(f"Error: Unknown command {text}. Commands: /quit")
        assert tui.is_open

    assert server.requests == []


@pytest.mark.parametrize(
    "text", ["/Users/me/a.py is broken", "/Users/me", "/quit now", "/tmp\nis full"]
)
async def test_other_messages_with_a_slash_go_to_the_model(
    open_tui: OpenTui, server: FakeServer, text: str
):
    server.say("I see.")

    async with open_tui() as tui:
        await tui.send(text)
        await tui.wait_for("I see.")

    messages = server.requests[0].body["messages"]
    assert messages == [{"role": "user", "content": text}]
