"""See in the TUI that gcode asks the model again. The fake server plays the model."""

from conftest import Gcode, OpenTui, read_session
from fake_server import FakeServer


async def test_retry_says_which_one_and_how_long_it_waits(
    open_tui: OpenTui, server: FakeServer
):
    server.fail(529, "over[/x]loaded\n\x1b[2Jnow", {"retry-after-ms": "1500"})
    server.fail(503, "still busy", {"retry-after-ms": "100"})
    server.say("Here I am.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Trying again (1/3) in 2s: ")
        await tui.wait_for("Trying again (1/3) in 1s: ")
        (line,) = [line for line in tui.lines if "Trying again" in line]
        assert "over[/x]loaded" in line
        assert tui.is_all_text
        await tui.wait_for("Trying again (2/3) in 1s: ")
        await tui.wait_for("Here I am.")
        await tui.wait_for_end()
        assert "Trying again" not in tui.screen


async def test_reply_that_broke_off_stays_and_the_next_try_follows(
    open_tui: OpenTui, server: FakeServer, waits: list[float]
):
    server.say(
        "Let me look.", tool_calls=[("bash", {"command": "ls"})], error="overloaded"
    )
    server.say("Once more.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Once more.")
        await tui.wait_for_end()
        you, broken, error, answer = tui.talk
        assert (you, broken, answer) == ("> Go", "Let me look.", "Once more.")
        # The command in the broken reply never ran, so it has no box
        assert error.startswith("Error: ")
        assert "overloaded" in error
    assert waits == [2.0]


async def test_esc_stops_the_wait_for_a_retry(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.fail(529, "overloaded", {"retry-after": "60"})
    server.say("Hello again.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Trying again (1/3) in 60s: ")
        await tui.press("escape")
        await tui.wait_for("Stopped.")
        await tui.wait_for_end()
        await tui.send("Go on")
        await tui.wait_for("Hello again.")

    ends = [line for line in read_session(gcode) if line["type"] == "run_end"]
    assert [end["stop_reason"] for end in ends] == ["aborted", "stop"]
