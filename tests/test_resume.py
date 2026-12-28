"""Go back to an old Session with /resume. The fake server plays the model."""

import asyncio
import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    Gcode,
    OpenTui,
    provider,
    read_lines,
    read_session,
    session_path,
    write_lines,
)
from fake_server import FakeServer
from tui import Tui

HINT = "Up and Down to choose, Enter to pick, Esc to leave"


def save_session(
    gcode: Gcode, server: FakeServer, prompt: str, reply: str = "Hello.", *options: str
) -> Path:
    """Do one Run in Print Mode, and return the file of its new Session."""
    before = set(gcode.settings.glob("sessions/*/*.jsonl"))
    server.say(reply)
    assert gcode.run(*options, prompt).returncode == 0
    (path,) = set(gcode.settings.glob("sessions/*/*.jsonl")) - before
    return path


def set_time(path: Path, time: datetime) -> None:
    """Make it look as if the file was written to at this time."""
    os.utime(path, (time.timestamp(), time.timestamp()))


def choices(tui: Tui) -> list[str]:
    """What the list above the input offers, from top to bottom."""
    lines = [line.strip() for line in tui.lines]
    start = lines.index(HINT) + 1
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("───"))
    return lines[start:end]


async def test_lists_the_sessions_of_this_folder(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    async with open_tui() as tui:
        # The names do not say the order: the second one was written to last
        today = datetime.now()
        long_ago = save_session(gcode, server, "add a README")
        set_time(long_ago, datetime(2025, 12, 26, 18, 3))
        last = save_session(gcode, server, "fix [bold]test_add\nin calc.py")
        set_time(last, today.replace(hour=14, minute=41))
        before = save_session(gcode, server, "what does calc.py do? " * 20)
        set_time(before, today.replace(hour=9, minute=12))

        await tui.send("/resume")
        await tui.wait_for(HINT)

        first, second, third = choices(tui)
        assert first == "today 14:41        fix [bold]test_add in calc.py"
        assert second.startswith("today 09:12        what does calc.py do? what")
        # It would need several lines
        assert second.endswith("…")
        assert third == "2025-12-26 18:03   add a README"


async def test_goes_on_with_the_picked_session(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.call_tools(("bash", {"command": "echo old; exit 3"}), input_tokens=1000)
    server.say("That was the old topic.")
    server.say("Something new.")
    server.say("The old one again.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("That was the old topic.")
        await tui.wait_for_end()
        picture = tui.picture
        old = session_path(gcode)
        old_lines = read_lines(old)
        await tui.send("/new")
        await tui.send("What else?")
        await tui.wait_for("Something new.")
        await tui.wait_for_end()
        (new,) = set(old.parent.glob("*.jsonl")) - {old}
        new_bytes = new.read_bytes()
        rules = gcode.project / "AGENTS.md"
        rules.write_text("New rule", encoding="utf-8")

        await tui.send("/resume")
        await tui.wait_for(HINT)
        await tui.press("down", "enter")
        await tui.wait_until(
            lambda: tui.picture == picture, "The old conversation looks different"
        )
        await tui.wait_for("project   fake/model   1,003 tokens")

        await tui.send("Go on")
        await tui.wait_for("The old one again.")
        await tui.wait_for_end()

    # All that the old Run has sent, its last reply, and the new message
    assert server.requests[-1].body["messages"] == [
        *server.requests[1].body["messages"],
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "That was the old topic."}],
        },
        {"role": "user", "content": "Go on"},
    ]
    assert "New rule" in server.requests[-1].body["system"]
    lines = read_lines(old)
    assert lines[: len(old_lines)] == old_lines
    assert [line["type"] for line in lines[len(old_lines) :]] == [
        "run_start",
        # The new rule
        "context",
        "message",
        "message",
        "run_end",
    ]
    assert new.read_bytes() == new_bytes


async def test_goes_on_with_the_model_of_that_session(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "small", "big")})
    save_session(gcode, server, "Hi", "I am big.", "--model", "fake/big")
    server.say("Still big.")

    async with open_tui() as tui:
        await tui.wait_for("project   fake/small   0 tokens")
        await tui.send("/resume")
        await tui.wait_for(HINT)
        await tui.press("enter")
        await tui.wait_for("project   fake/big   2 tokens")
        await tui.send("Who are you?")
        await tui.wait_for("Still big.")
        assert tui.talk == ["> Hi", "I am big.", "> Who are you?", "Still big."]

    assert server.requests[-1].body["model"] == "big"


@pytest.mark.parametrize(
    ("old_provider", "problem"),
    [
        ({}, "does not list old/model."),
        (
            {"old": {"apiKey": "$GCODE_TEST_NO_KEY"}},
            "Error: The environment variable GCODE_TEST_NO_KEY is not set.",
        ),
    ],
)
async def test_keeps_the_current_model_when_the_old_one_cannot_be_used(
    open_tui: OpenTui,
    gcode: Gcode,
    server: FakeServer,
    old_provider: dict[str, Any],
    problem: str,
):
    fake = provider(server, "model")
    gcode.write_models({"old": fake})
    save_session(gcode, server, "Hi")
    changed = {name: fake | changes for name, changes in old_provider.items()}
    gcode.write_models({"fake": fake} | changed)
    server.say("Hello again.")

    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for(HINT)
        await tui.press("enter")
        # The path of models.json may need several lines
        await tui.wait_until(
            lambda: f"{problem} gcode goes on with fake/model." in " ".join(tui.talk),
            "No error",
        )
        assert tui.talk[:2] == ["> Hi", "Hello."]
        await tui.wait_for("project   fake/model   2 tokens")
        await tui.send("Go on")
        await tui.wait_for("Hello again.")

    request = server.requests[-1].body
    assert request["model"] == "model"
    assert [message["content"] for message in request["messages"]] == [
        "Hi",
        [{"type": "text", "text": "Hello."}],
        "Go on",
    ]
    # The next time, it goes on with the Model that it used last
    runs = [line for line in read_session(gcode) if line["type"] == "run_start"]
    assert [run["provider"] for run in runs] == ["old", "fake"]


def make_newer(path: Path) -> None:
    """Only the version and the folder are as this gcode knows them."""
    header = read_lines(path)[0]
    newer = {"version": 2, "cwd": header["cwd"]}
    write_lines(path, [newer, {"new": "shape"}, {"type": "message", "message": None}])


def break_the_reply(path: Path) -> None:
    *lines, reply, run_end = read_lines(path)
    del reply["message"]
    write_lines(path, [*lines, reply, run_end])


@pytest.mark.parametrize(
    ("change", "shown", "problem"),
    [
        (
            make_newer,
            "(saved by a newer gcode)",
            "Error: A newer gcode saved the Session in",
        ),
        (break_the_reply, "The old one", "Error: Cannot read line 5 of"),
    ],
)
async def test_stays_in_the_conversation_when_the_file_cannot_be_used(
    open_tui: OpenTui,
    gcode: Gcode,
    server: FakeServer,
    change: Callable[[Path], None],
    shown: str,
    problem: str,
):
    old = save_session(gcode, server, "The old one")
    server.say("One.")
    server.say("Two.")

    async with open_tui() as tui:
        await tui.send("Say one")
        await tui.wait_for("One.")
        await tui.wait_for_end()
        change(old)
        before = old.read_bytes()
        await tui.send("/resume")
        await tui.wait_for(HINT)
        # The change was the last time that a file was written to
        assert choices(tui)[0].endswith(f"   {shown}")
        await tui.press("enter")
        await tui.wait_for(problem)
        assert tui.talk[:2] == ["> Say one", "One."]
        await tui.send("Say two")
        await tui.wait_for("Two.")

    assert [message["content"] for message in server.requests[-1].body["messages"]] == [
        "Say one",
        [{"type": "text", "text": "One."}],
        "Say two",
    ]
    assert old.read_bytes() == before


async def test_file_that_cannot_be_opened_is_an_error(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    path = save_session(gcode, server, "The old one")

    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for("The old one")
        path.chmod(0)
        await tui.press("enter")
        await tui.wait_for("Permission denied")
        # Now it cannot be listed either
        await tui.send("/new")
        await tui.wait_until(lambda: tui.talk == [], "The screen is not empty")
        await tui.send("/resume")
        await tui.wait_for("Permission denied")


async def test_pasting_leaves_the_list(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    save_session(gcode, server, "The old one")
    server.say("Something new.")

    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for("The old one")
        await tui.send("What else?")
        await tui.wait_for("Something new.")
        assert tui.talk == ["> What else?", "Something new."]


async def test_says_when_there_is_nothing_to_go_back_to(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    # The Sessions of these two are saved in the same place
    gcode.cwd = gcode.project / "work-shop"
    gcode.cwd.mkdir()
    other = save_session(gcode, server, "In another folder")
    gcode.project = gcode.project / "work" / "shop"
    gcode.project.mkdir(parents=True)
    # gcode was killed before the first message
    lines = read_lines(other)
    header = lines[0] | {"cwd": str(gcode.project)}
    write_lines(other.with_name("no-message.jsonl"), [header, *lines[1:3]])
    other.with_name("empty.jsonl").touch()

    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for("Error: There is no conversation to go back to in")
        assert HINT not in tui.screen
        assert "In another folder" not in tui.screen


async def test_shows_the_end_of_the_old_conversation(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    long = "\n\n".join(f"Part {number}" for number in range(1, 61))
    save_session(gcode, server, "Tell me more", long)

    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for(HINT)
        await tui.press("enter")
        await tui.wait_for("Part 60")
        await tui.scroll_up()
        await tui.wait_until(lambda: "Part 60" not in tui.screen, "Still at the end")
        await tui.send("/resume")
        await tui.wait_for(HINT)
        await tui.press("enter")
        await tui.wait_for("Part 60")


async def test_list_always_begins_at_the_top(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    path = save_session(gcode, server, "Number 0")
    text = path.read_text(encoding="utf-8")
    set_time(path, datetime(2025, 1, 1))
    # More than the list can show at once
    for number in range(1, 15):
        copy = path.with_name(f"{number}.jsonl")
        copy.write_text(text.replace("Number 0", f"Number {number}"), encoding="utf-8")
        set_time(copy, datetime(2025, 1, 1 + number))

    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for("Number 14")
        # From the first one up to the last one
        await tui.press("up")
        await tui.wait_for("Number 0")
        assert "Number 14" not in tui.screen
        await tui.press("escape")
        await tui.send("/resume")
        await tui.wait_for("Number 14")
        await tui.press("enter")
        await tui.wait_for("> Number 14")


async def test_loses_no_waiting_message(
    open_tui: OpenTui,
    gcode: Gcode,
    server: FakeServer,
    draw_replies: asyncio.Event,
):
    """The Run has ended, but the screen is slow and has not drawn the end yet."""
    save_session(gcode, server, "The old one")
    never_sent = threading.Event()
    server.say("Hel", never_sent)

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')
        await tui.press("escape")
        await tui.wait_for_end()
        await tui.send("/resume")
        await tui.wait_for(HINT)
        await tui.press("down", "enter")
        draw_replies.set()
        await tui.wait_until(
            lambda: tui.talk == ["> The old one", "Hello."], "No old conversation"
        )
        # It is back in the input
        assert "use tabs" in tui.screen
        assert "Waiting:" not in tui.screen
    never_sent.set()


# Only to see how long CI takes
