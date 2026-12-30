"""Check how the tests read the screen of the TUI."""

import asyncio
import threading

from conftest import OpenTui
from fake_server import FakeServer


async def test_waits_for_a_reply_that_takes_the_place_of_its_preview(
    open_tui: OpenTui, server: FakeServer, removes_text: asyncio.Event
):
    """For a moment, Textual has neither of them. It does not show this to the user."""
    end = threading.Event()
    server.say("Hel", end, "lo")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        end.set()
        await removes_text.wait()
        # This is there all the time
        await tui.wait_for("> Go")
        assert tui.talk == ["> Go", "Hello"]
