"""Type commands such as /quit in the TUI. The fake server plays the model."""

import asyncio
import threading

import pytest
from conftest import (
    Gcode,
    OpenTui,
    provider,
    read_lines,
    read_session,
    session_path,
)
from fake_server import FakeServer


async def test_quit_leaves_gcode(open_tui: OpenTui, server: FakeServer):
    async with open_tui() as tui:
        await tui.send("/quit")
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")

    assert server.requests == []


@pytest.mark.parametrize("text", ["/qiut", "/", "/Users", "/skill"])
async def test_unknown_command_says_which_ones_there_are(
    open_tui: OpenTui, server: FakeServer, text: str
):
    async with open_tui() as tui:
        await tui.send(text)
        await tui.wait_for(
            f"Error: Unknown command {text}. "
            "Commands: /new, /resume, /model, /effort, /quit, /skill:name"
        )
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


async def test_new_starts_an_empty_conversation(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.call_tools(("bash", {"command": "echo old"}), input_tokens=1000)
    server.say("That was the old topic.")
    server.say("Something new.", input_tokens=20, output_tokens=3)

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("That was the old topic.")
        await tui.wait_for_end()
        old = session_path(gcode)
        before = old.read_bytes()

        await tui.send("/new")
        await tui.wait_until(lambda: tui.talk == [], "The screen is not empty")
        await tui.wait_for("project   fake/model   0 tokens")
        # There is no file before the first Run
        assert session_path(gcode) == old

        await tui.send("What else?")
        await tui.wait_for("Something new.")
        await tui.wait_for("project   fake/model   23 tokens")
        assert tui.talk == ["> What else?", "Something new."]

    messages = server.requests[-1].body["messages"]
    assert messages == [{"role": "user", "content": "What else?"}]
    assert old.read_bytes() == before
    (new,) = set(old.parent.glob("*.jsonl")) - {old}
    assert [line["type"] for line in read_lines(new)] == [
        "session",
        "run_start",
        "context",
        "message",
        "message",
        "run_end",
    ]


async def test_new_reads_the_context_files_again(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    rules = gcode.project / "AGENTS.md"
    rules.write_text("Old rule", encoding="utf-8")
    server.say("One.")
    server.say("Two.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("One.")
        await tui.wait_for_end()
        rules.write_text("New rule", encoding="utf-8")
        await tui.send("/new")
        await tui.send("Go")
        await tui.wait_for("Two.")

    old, new = [request.body["system"] for request in server.requests]
    assert "Old rule" in old
    assert "New rule" in new
    assert "Old rule" not in new


async def test_new_loses_no_waiting_message(
    open_tui: OpenTui, server: FakeServer, draw_replies: asyncio.Event
):
    """The Run has ended, but the screen is slow and has not drawn the end yet."""
    never_sent = threading.Event()
    server.say("Hel", never_sent)
    server.say("With tabs now.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')
        await tui.press("escape")
        await tui.wait_for_end()
        await tui.send("/new")
        draw_replies.set()
        await tui.wait_until(lambda: tui.talk == [], "The screen is not empty")
        # It is back in the input
        await tui.press("enter")
        await tui.wait_for("With tabs now.")
    never_sent.set()

    messages = server.requests[-1].body["messages"]
    assert messages == [{"role": "user", "content": "use tabs"}]


@pytest.mark.parametrize("command", ["/new", "/resume", "/model", "/effort"])
async def test_during_a_run_a_command_only_says_to_stop_it_first(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, command: str
):
    end = threading.Event()
    server.say("Hel", end, "lo")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send(command)
        error = f"Error: Stop gcode with Esc first, then type {command} again"
        await tui.wait_for(error)
        end.set()
        await tui.wait_for("Hello")
        await tui.wait_for_end()
        assert tui.talk == ["> Go", "Hello", error]

    assert read_session(gcode)[-1]["stop_reason"] == "stop"


async def test_model_goes_on_with_the_picked_one(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    # Words in brackets are no formatting
    gcode.write_models(
        {"fake": provider(server, "small", "big[1m]"), "other": provider(server, "big")}
    )
    server.say("Hello.")
    server.say("I am big.")

    async with open_tui() as tui:
        await tui.send("Hi")
        await tui.wait_for("Hello.")
        await tui.wait_for_end()
        await tui.send("/model")
        await tui.wait_for("other/big")
        names = [line.strip() for line in tui.lines if "/" in line]
        assert names == [
            "fake/small",
            "fake/big[1m]",
            "other/big",
            # The line below the input
            "project   fake/small   2 tokens",
        ]
        await tui.press("down", "enter")
        await tui.wait_for("project   fake/big[1m]   2 tokens")
        assert "other/big" not in tui.screen
        await tui.send("Who are you?")
        await tui.wait_for("I am big.")
        await tui.wait_for_end()
        assert tui.talk == ["> Hi", "Hello.", "> Who are you?", "I am big."]

    first, second = [request.body for request in server.requests]
    assert (first["model"], second["model"]) == ("small", "big[1m]")
    assert second["messages"] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": [{"type": "text", "text": "Hello."}]},
        {"role": "user", "content": "Who are you?"},
    ]
    runs = [line for line in read_session(gcode) if line["type"] == "run_start"]
    assert [run["model"] for run in runs] == ["small", "big[1m]"]


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_list_of_models_closes_without_picking_one(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, key: str
):
    gcode.write_models({"fake": provider(server, "first", "second")})
    server.say("Hello.")

    async with open_tui() as tui:
        await tui.send("/model")
        await tui.wait_for("Enter to pick, Esc to leave")
        await tui.press("down", key)
        await tui.wait_until(
            lambda: "fake/second" not in tui.screen, "The list is still open"
        )
        await tui.wait_for("project   fake/first   0 tokens")
        await tui.send("Hi")
        await tui.wait_for("Hello.")

    assert server.requests[0].body["model"] == "first"


async def test_typing_leaves_the_list_of_models(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "first", "second")})
    server.say("Hello.")

    async with open_tui() as tui:
        await tui.send("/model")
        await tui.wait_for("fake/second")
        await tui.press("down")
        await tui.type("Hi")
        assert "fake/second" not in tui.screen
        await tui.press("enter")
        await tui.wait_for("Hello.")

    assert server.requests[0].body["model"] == "first"


@pytest.mark.parametrize("key", ["shift+enter", "ctrl+j"])
async def test_new_line_leaves_the_list_of_models(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, key: str
):
    gcode.write_models({"fake": provider(server, "first", "second")})

    async with open_tui() as tui:
        await tui.send("/model")
        await tui.wait_for("fake/second")
        await tui.press(key)
        assert "fake/second" not in tui.screen


async def test_model_that_cannot_be_used_is_an_error(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    no_key = provider(server, "model") | {"apiKey": "$GCODE_TEST_NO_KEY"}
    gcode.write_models({"fake": provider(server, "model"), "broken": no_key})
    server.say("Hello.")

    async with open_tui() as tui:
        await tui.send("/model")
        await tui.wait_for("broken/model")
        await tui.press("down", "enter")
        await tui.wait_for(
            "Error: The environment variable GCODE_TEST_NO_KEY is not set"
        )
        await tui.wait_for("project   fake/model   0 tokens")
        await tui.send("Hi")
        await tui.wait_for("Hello.")

    assert server.requests[0].body["model"] == "model"


async def test_broken_models_file_is_an_error(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.say("Hello.")

    async with open_tui() as tui:
        (gcode.settings / "models.json").write_text("{", encoding="utf-8")
        await tui.send("/model")
        await tui.wait_for("Error: Cannot use")
        await tui.send("Hi")
        await tui.wait_for("Hello.")
