"""Set the Effort with --effort and /effort, and look at what is sent and saved."""

from typing import Any

import pytest
from conftest import Gcode, OpenTui, provider, read_session
from fake_server import FakeServer
from tui import Tui


def sent_efforts(server: FakeServer) -> list[dict[str, Any] | None]:
    """Return what each request says about the Effort. None when it says nothing."""
    return [request.body.get("output_config") for request in server.requests]


def saved_efforts(gcode: Gcode) -> list[str | None]:
    """Return the Effort of each Run in the only Session."""
    lines = read_session(gcode)
    return [line["effort"] for line in lines if line["type"] == "run_start"]


@pytest.mark.parametrize("level", ["low", "medium", "high", "xhigh", "max"])
def test_every_request_of_the_run_has_the_effort(
    gcode: Gcode, server: FakeServer, level: str
):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("bash", {"command": "echo hi"}))
    # A Retry asks for the same
    server.fail(500, "try again")
    server.say("Done.")

    result = gcode.run("-p", "--effort", level, "Go")

    assert result.returncode == 0
    assert result.stdout == "Done.\n"
    assert sent_efforts(server) == [{"effort": level}] * 3
    assert saved_efforts(gcode) == [level]


def test_continue_keeps_the_effort_of_the_last_run(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    for options in (
        [],
        ["-c"],
        ["-c", "--effort", "high"],
        ["-c"],
        ["-c", "--effort", "low"],
        ["-c"],
    ):
        server.say("Hello.")
        assert gcode.run("-p", *options, "Go").returncode == 0

    assert saved_efforts(gcode) == [None, None, "high", "high", "low", "low"]
    # Without an Effort, the request does not even have the field
    assert ["output_config" in request.body for request in server.requests] == [
        *[False] * 2,
        *[True] * 4,
    ]
    high, low = {"effort": "high"}, {"effort": "low"}
    assert sent_efforts(server) == [None, None, high, high, low, low]


@pytest.mark.parametrize("word", ["hihg", "High", "default", ""])
def test_any_other_word_is_an_error(gcode: Gcode, server: FakeServer, word: str):
    gcode.write_models({"fake": provider(server, "model")})

    result = gcode.run("-p", "--effort", word, "Go")

    assert result.returncode == 2
    assert result.stdout == ""
    assert f"--effort: invalid choice: '{word}'" in result.stderr
    assert server.requests == []


async def pick_effort(tui: Tui, *keys: str) -> None:
    """Open the list of /effort, press the keys, and take what is then highlighted."""
    await tui.send("/effort")
    await tui.wait_for("Enter to pick, Esc to leave")
    await tui.press(*keys, "enter")


async def say_hi(tui: Tui, server: FakeServer) -> None:
    server.say("Hello.")
    await tui.send("Hi")
    await tui.wait_for_end()


async def test_effort_goes_on_with_the_picked_level(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    async with open_tui() as tui:
        await say_hi(tui, server)
        await tui.wait_for("project   fake/model   2 tokens")
        await tui.send("/effort")
        await tui.wait_for("Enter to pick, Esc to leave")
        lines = [line.strip() for line in tui.lines]
        start = lines.index("default")
        assert lines[start : start + 6] == [
            "default",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        ]
        # It begins at the current one
        await tui.press("down", "down", "down", "enter")
        await tui.wait_for("project   fake/model   high   2 tokens")
        assert "xhigh" not in tui.screen
        await say_hi(tui, server)

        await pick_effort(tui, "down")
        await tui.wait_for("project   fake/model   xhigh   4 tokens")
        await say_hi(tui, server)

        await pick_effort(tui, "up", "up", "up", "up")
        await tui.wait_for("project   fake/model   6 tokens")
        await say_hi(tui, server)

    # Going back to the default counts too
    server.say("Hello.")
    assert gcode.run("-p", "-c", "Hi").returncode == 0

    high, xhigh = {"effort": "high"}, {"effort": "xhigh"}
    assert sent_efforts(server) == [None, high, xhigh, None, None]
    assert saved_efforts(gcode) == [None, "high", "xhigh", None, None]


async def test_model_and_new_keep_the_effort(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "small", "big")})

    async with open_tui() as tui:
        await pick_effort(tui, "down")
        await tui.wait_for("project   fake/small   low   0 tokens")
        await tui.send("/model")
        await tui.wait_for("fake/big")
        await tui.press("down", "enter")
        await tui.wait_for("project   fake/big   low   0 tokens")
        await say_hi(tui, server)
        await tui.send("/new")
        await tui.wait_until(lambda: tui.talk == [], "The screen is not empty")
        await tui.wait_for("project   fake/big   low   0 tokens")
        await say_hi(tui, server)

    assert sent_efforts(server) == [{"effort": "low"}] * 2


@pytest.mark.parametrize(
    ("old", "now", "footer"),
    [
        (["--effort", "high"], [], "project   fake/model   high   2 tokens"),
        # Without one is also how the old conversation was
        ([], ["down"], "project   fake/model   2 tokens"),
    ],
)
async def test_resume_goes_on_with_the_effort_of_that_session(
    open_tui: OpenTui,
    gcode: Gcode,
    server: FakeServer,
    old: list[str],
    now: list[str],
    footer: str,
):
    server.say("Hello.")
    assert gcode.run("-p", *old, "The old one").returncode == 0

    async with open_tui() as tui:
        await pick_effort(tui, *now)
        await tui.send("/resume")
        await tui.wait_for("The old one")
        await tui.press("enter")
        await tui.wait_for(footer)
        await say_hi(tui, server)

    first, second = sent_efforts(server)
    assert first == second


def test_provider_that_refuses_the_effort_is_an_error(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(400, "effort max is not supported")

    result = gcode.run("-p", "--effort", "max", "Go")

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    assert "effort max is not supported" in result.stderr
