"""Talk to gcode in the TUI like a user does. The fake server plays the model."""

import asyncio
import os
import sys
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from types import ModuleType

import pytest
from conftest import Gcode, provider, read_session, session_path
from fake_server import FakeServer
from faux import Faux
from tui import Tui, run_tui

from gcode.ai.api import anthropic_messages
from gcode.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Context,
    Model,
    StartEvent,
    TextDeltaEvent,
    ThinkingDeltaEvent,
)
from gcode.coding_agent import agent_session
from gcode.coding_agent.agent_session import AgentSession
from gcode.coding_agent.interactive.interactive_mode import InteractiveMode
from gcode.coding_agent.model_config import select_model
from gcode.coding_agent.session_manager import SessionManager

OpenTui = Callable[[], AbstractAsyncContextManager[Tui]]


@pytest.fixture
def open_tui(
    gcode: Gcode, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> OpenTui:
    """Open the TUI in the project folder, with the fake server as the model."""
    for name, value in gcode.env.items():
        monkeypatch.setenv(name, value)
    gcode.write_models({"fake": provider(server, "model")})

    def open_it() -> AbstractAsyncContextManager[Tui]:
        manager = SessionManager(gcode.project, "interactive")
        session = AgentSession(select_model(), gcode.project, manager)
        return run_tui(InteractiveMode(session, gcode.project))

    return open_it


async def test_two_runs_in_a_row(open_tui: OpenTui, gcode: Gcode, server: FakeServer):
    server.say("It adds two numbers.")
    server.say("Yes, I am.")

    async with open_tui() as tui:
        await tui.send("What does calc.py do?")
        await tui.wait_for("It adds two numbers.")
        await tui.wait_for_end()
        await tui.send("Are you sure?")
        await tui.wait_for("Yes, I am.")
        await tui.wait_for_end()

        # The whole conversation is there, from top to bottom
        talk = [line.strip() for line in tui.lines if line.strip()]
        assert talk[:4] == [
            "> What does calc.py do?",
            "It adds two numbers.",
            "> Are you sure?",
            "Yes, I am.",
        ]

    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "What does calc.py do?"},
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "It adds two numbers."}],
        },
        {"role": "user", "content": "Are you sure?"},
    ]
    runs = [line for line in read_session(gcode) if line["type"] == "run_start"]
    assert [run["mode"] for run in runs] == ["interactive", "interactive"]


async def test_the_screen_goes_on_while_the_library_loads(
    open_tui: OpenTui, server: FakeServer, monkeypatch: pytest.MonkeyPatch
):
    """The first message loads the anthropic library. That takes most of a second."""
    loaded = threading.Event()

    class SlowModule(ModuleType):
        def __getattr__(self, name: str) -> object:
            if name != "stream_anthropic_messages":
                raise AttributeError(name)
            assert loaded.wait(5), "gcode did nothing else while it was loading"
            return anthropic_messages.stream_anthropic_messages

    name = anthropic_messages.__name__
    monkeypatch.setitem(sys.modules, name, SlowModule(name))
    server.say("Hi!")

    async with open_tui() as tui:
        await tui.send("Hello")
        await tui.wait_for("> Hello")
        await tui.wait_for("Working...")
        await tui.type("Next")
        await tui.wait_for("Next")
        loaded.set()
        await tui.wait_for("Hi!")


async def test_text_appears_while_it_arrives(open_tui: OpenTui, server: FakeServer):
    rest, more = threading.Event(), threading.Event()
    server.say("First **bo", rest, "ld** words.\n\n- one\n", more, "- two\n")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("First **bo")
        rest.set()
        await tui.wait_for("First bold words.")
        await tui.wait_for("• one")
        more.set()
        await tui.wait_for("• two")
        await tui.wait_for_end()
        # Nothing is there twice
        assert tui.screen.count("First") == 1
        assert tui.screen.count("one") == 1


async def test_thinking_is_only_mentioned(open_tui: OpenTui, server: FakeServer):
    answer, end = threading.Event(), threading.Event()
    server.say(answer, "42", end, thinking="Let me see.", signature="signed")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Thinking... ")
        answer.set()
        await tui.wait_for("42")
        await tui.wait_for("Working... ")
        assert "Let me see." not in tui.screen
        end.set()
        await tui.wait_for_end()
        assert "Let me see." not in tui.screen


async def test_text_appears_when_the_model_thinks_again(
    open_tui: OpenTui, monkeypatch: pytest.MonkeyPatch
):
    async def stream(
        model: Model, context: Context
    ) -> AsyncIterator[AssistantMessageEvent]:
        reply = AssistantMessage(provider="fake", api=model.api, model=model.id)
        yield StartEvent(partial=reply)
        yield TextDeltaEvent(delta="Let me see.", partial=reply)
        yield ThinkingDeltaEvent(delta="Hm", partial=reply)
        await asyncio.Event().wait()

    monkeypatch.setattr(agent_session, "stream", stream)

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Thinking... ")
        await tui.wait_for("Let me see.")
        await tui.press("escape")
        await tui.wait_for("Stopped.")


async def test_a_crash_in_a_reply_does_not_mix_up_the_next_one(
    open_tui: OpenTui, faux: Faux, monkeypatch: pytest.MonkeyPatch
):
    async def crash(
        model: Model, context: Context
    ) -> AsyncIterator[AssistantMessageEvent]:
        reply = AssistantMessage(provider="fake", api=model.api, model=model.id)
        yield StartEvent(partial=reply)
        yield TextDeltaEvent(delta="Half an ans", partial=reply)
        # Time to draw it
        await asyncio.sleep(0.05)
        raise KeyError("a bug")

    streams = iter([crash, faux.stream])
    monkeypatch.setattr(
        agent_session,
        "stream",
        lambda model, context: next(streams)(model, context),
    )
    faux.say("All good.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("KeyError: 'a bug'")
        await tui.wait_for_end()
        await tui.send("Again")
        await tui.wait_for("All good.")
        assert tui.screen.index("> Again") < tui.screen.index("All good.")


async def test_a_complete_reply_looks_as_if_it_had_come_at_once(
    open_tui: OpenTui, server: FakeServer
):
    # Only the last piece says what the first one means
    server.say("See [the ", "guide][g].\n\n", "1. one\n\n1. two\n", "\n[g]: http://x\n")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("See the guide.")
        await tui.wait_for_end()
        talk = [line.strip() for line in tui.lines if line.strip()]
        assert talk[1:4] == ["See the guide.", "1. one", "2. two"]


async def test_a_reader_keeps_the_place_when_the_reply_is_complete(
    open_tui: OpenTui, server: FakeServer
):
    end = threading.Event()
    lines = "\n\n".join(f"line {number}" for number in range(50))
    server.say(lines, end, "\n\nthe end")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("line 49")
        await tui.scroll_up()
        await tui.wait_until(
            lambda: "line 49" not in tui.screen, "The end is still visible"
        )
        # Without the scroll bar on the right
        before = [line[:20].strip() for line in tui.lines[:30]]
        end.set()
        await tui.wait_for_end()
        assert [line[:20].strip() for line in tui.lines[:30]] == before


async def test_a_tool_shows_its_name(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    (gcode.project / "calc.py").write_text("SECRET = 1\n", encoding="utf-8")
    server.say("Let me look.", tool_calls=[("read", {"path": "calc.py"})])
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        talk = [line.strip() for line in tui.lines if line.strip()]
        assert talk[:4] == ["> Go", "Let me look.", "read", "Done."]


async def test_model_error_shows_up_and_gcode_stays_open(
    open_tui: OpenTui, server: FakeServer
):
    server.fail(401, "this key is not [/bold] valid")
    server.say("Now it works.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Error: ")
        await tui.wait_for("this key is not [/bold] valid")
        await tui.wait_for_end()
        await tui.send("Again")
        await tui.wait_for("Now it works.")


async def test_answer_that_got_too_long_says_so(open_tui: OpenTui, server: FakeServer):
    server.say("Once upon a", stop_reason="max_tokens")

    async with open_tui() as tui:
        await tui.send("Tell me a story")
        await tui.wait_for("Once upon a")
        await tui.wait_for("raise maxTokens")


async def test_session_that_cannot_be_written_is_an_error(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    # A file where the folder should be
    sessions = gcode.settings / "sessions"
    sessions.write_text("", encoding="utf-8")
    server.say("Now it works.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Error: Cannot save the Session")
        assert server.requests == []
        sessions.unlink()
        await tui.send("Again")
        await tui.wait_for("Now it works.")


async def test_session_that_cannot_be_written_anymore_is_an_error(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    end = threading.Event()
    server.say("Hel", end, "lo")
    server.say("Now it works.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        session_path(gcode).chmod(0o400)
        end.set()
        await tui.wait_for("Error: Cannot save the Session")
        await tui.wait_for_end()
        session_path(gcode).chmod(0o600)
        await tui.send("Again")
        await tui.wait_for("Now it works.")


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_stop_while_the_model_answers(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, key: str
):
    never_sent = threading.Event()
    server.say("Hel", never_sent, "lo")
    server.say("Still here.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.press(key)
        await tui.wait_for("Stopped.")
        await tui.wait_for_end()
        await tui.send("Go on")
        await tui.wait_for("Still here.")
        await tui.wait_for_end()
    never_sent.set()

    ends = [line for line in read_session(gcode) if line["type"] == "run_end"]
    assert [end["stop_reason"] for end in ends] == ["aborted", "stop"]


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_stop_while_a_command_runs(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, key: str
):
    started = gcode.project / "pid"
    server.call_tools(("bash", {"command": "echo $$ > pid; sleep 60; echo late"}))
    server.say("Still here.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_until(
            lambda: started.exists() and started.read_text(encoding="utf-8"),
            "No command is running",
        )
        await tui.press(key)
        await tui.wait_for("Stopped.")
        await tui.wait_for_end()
        with pytest.raises(ProcessLookupError):
            os.killpg(int(started.read_text(encoding="utf-8")), 0)
        await tui.send("Go on")
        await tui.wait_for("Still here.")


def asked(server: FakeServer) -> list[str]:
    """Return what the user has said, as the model got it in the last request."""
    messages = server.requests[-1].body["messages"]
    return [message["content"] for message in messages if message["role"] == "user"]


async def test_a_message_can_have_several_lines(open_tui: OpenTui, server: FakeServer):
    server.say("I see.")

    async with open_tui() as tui:
        await tui.type("a b")
        await tui.press("shift+enter")
        await tui.type("c")
        await tui.press("ctrl+j")
        # As a terminal sends it: a line can end in three ways
        await tui.paste("def f():\r    pass\r\nf()\n")
        await tui.wait_for("    pass")
        assert server.requests == []
        await tui.press("enter")
        await tui.wait_for("I see.")

    assert asked(server) == ["a b\nc\ndef f():\n    pass\nf()"]


async def test_enter_without_a_message_does_nothing(
    open_tui: OpenTui, server: FakeServer
):
    async with open_tui() as tui:
        await tui.press("enter", "space", "enter")

    assert server.requests == []


async def test_enter_during_a_run_keeps_the_text(open_tui: OpenTui, server: FakeServer):
    end = threading.Event()
    server.say("Hel", end, "lo")
    server.say("Bye.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send("too early")
        end.set()
        await tui.wait_for("Hello")
        await tui.wait_for_end()
        assert len(server.requests) == 1
        await tui.wait_for("too early")
        await tui.press("enter")
        await tui.wait_for("Bye.")

    assert asked(server) == ["Go", "too early"]


async def test_ctrl_c_clears_the_input_and_then_quits(open_tui: OpenTui):
    async with open_tui() as tui:
        await tui.type("abc")
        await tui.press("escape")
        await tui.wait_for("abc")
        await tui.press("ctrl+c")
        await tui.wait_until(lambda: "abc" not in tui.screen, "The input is not empty")
        await tui.press("ctrl+c")
        await tui.wait_for("Press Ctrl+C again to quit")
        assert tui.is_open
        # The offer ends after 2 seconds, and it all starts again
        await tui.wait_until(
            lambda: "again to quit" not in tui.screen, "The offer does not end"
        )
        await tui.press("ctrl+c")
        await tui.wait_for("Press Ctrl+C again to quit")
        assert tui.is_open
        await tui.press("ctrl+c")
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")


async def test_ctrl_c_quits_only_twice_in_a_row(open_tui: OpenTui):
    async with open_tui() as tui:
        await tui.press("ctrl+c", "a", "ctrl+c", "ctrl+c")
        await tui.wait_for("Press Ctrl+C again to quit")
        assert tui.is_open


async def test_ctrl_d_quits_only_when_the_input_is_empty(
    open_tui: OpenTui, server: FakeServer
):
    end = threading.Event()
    server.say("Hel", end, "lo")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.press("ctrl+d")
        end.set()
        await tui.wait_for("Hello")
        await tui.wait_for_end()
        await tui.type("abc")
        await tui.press("ctrl+d")
        await tui.wait_for("abc")
        assert tui.is_open
        await tui.press("backspace", "backspace", "backspace", "ctrl+d")
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")


async def test_ctrl_c_copies_selected_text_and_does_nothing_else(
    open_tui: OpenTui, server: FakeServer
):
    end = threading.Event()
    server.say("Some words", end, " more")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Some words")
        await tui.select("words")
        await tui.press("ctrl+c")
        assert tui.clipboard == "words"
        end.set()
        # It has not stopped the Run
        await tui.wait_for("Some words more")
        await tui.wait_for_end()

        await tui.type("abc")
        await tui.press("shift+left", "shift+left", "ctrl+c")
        assert tui.clipboard == "bc"
        await tui.wait_for("abc")
        # Nothing is selected anymore, so the next one clears the input
        await tui.press("ctrl+c")
        await tui.wait_until(lambda: "abc" not in tui.screen, "The input is not empty")


# Red, clear the screen, a window title, a link, and two old short ones
CODES = (
    "\x1b[1;31m",
    "\x1b[2J",
    "\x1b]0;title\x07",
    "\x1b]8;;http://x\x1b\\",
    "\x1bM",
    "\x9b2J",
)


def assert_no_codes(tui: Tui) -> None:
    """Check that the terminal gets nothing but text."""
    strange = {char for char in "".join(tui.lines) if not char.isprintable()}
    assert strange == set()


async def test_formatting_words_are_drawn_as_they_are(
    open_tui: OpenTui, server: FakeServer
):
    server.say("See [/bold] and <b>.\n\n<div>\n[red]\n</div>")
    server.call_tools(("[/tool]", {}))
    server.say("Bye.")

    async with open_tui() as tui:
        await tui.send("Is [/bold] a [red]word[/red]?")
        await tui.wait_for("> Is [/bold] a [red]word[/red]?")
        await tui.wait_for("See [/bold] and <b>.")
        await tui.wait_for("<div>")
        await tui.wait_for("[red]")
        await tui.wait_for_end()
        await tui.send("Go")
        await tui.wait_for("[/tool]")
        await tui.wait_for("Bye.")


async def test_escape_codes_never_reach_the_terminal(
    open_tui: OpenTui, server: FakeServer
):
    codes = "".join(CODES)
    # Two codes arrive in pieces, and the last one has no end
    pieces = [
        f"a{codes}b\x1b",
        "[3",
        "1mc\x1b]0;ti",
        "tle",
        "\x07d\x07\x00e\x1b[3",
    ]
    server.say(*pieces, tool_calls=[(f"to{codes}ol", {})])
    server.fail(400, f"wr{codes}ong")

    async with open_tui() as tui:
        await tui.send(f"he{codes}llo")
        await tui.wait_for("> hello")
        await tui.wait_for("abcde")
        await tui.wait_for("tool")
        await tui.wait_for("wrong")
        assert_no_codes(tui)

    # The model still gets back what it has said
    reply = server.requests[1].body["messages"][1]
    assert reply["content"][0]["text"] == "".join(pieces)


async def test_codes_are_gone_while_the_text_arrives(
    open_tui: OpenTui, server: FakeServer
):
    rest, end = threading.Event(), threading.Event()
    server.say("red: \x1b[3", rest, "1mred\ud83d", end)

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("red:")
        assert_no_codes(tui)
        assert "[3" not in tui.screen
        rest.set()
        await tui.wait_for("red: red")
        assert_no_codes(tui)
        end.set()


async def test_strange_line_ends_do_not_mix_up_the_text(
    open_tui: OpenTui, server: FakeServer
):
    # Python counts all of these as line ends, but Markdown only the last two kinds
    pieces = [
        "one\u2028two\x0cthree\x85four\n\n",
        "five\n\n",
        "- six\r\n- seven\n",
        "\nend",
    ]
    server.say(*pieces)

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("end")
        await tui.wait_for_end()
        for word in ("one", "two", "three", "four", "five", "six", "seven", "end"):
            assert tui.screen.count(word) == 1


async def test_last_line_has_the_folder_the_model_and_the_tokens(
    open_tui: OpenTui, server: FakeServer
):
    server.call_tools(("guess", {}), input_tokens=1000, output_tokens=20)
    server.say(
        "Done.",
        input_tokens=5,
        output_tokens=9,
        cache_read_tokens=150,
        cache_write_tokens=50,
    )

    async with open_tui() as tui:
        await tui.wait_for("project   fake/model   0 tokens")
        await tui.send("Go")
        await tui.wait_for("Done.")
        # Both replies count, and all that was sent and received
        await tui.wait_for("project   fake/model   1,234 tokens")


async def test_a_new_message_scrolls_to_the_end(open_tui: OpenTui, server: FakeServer):
    server.say("\n\n".join(f"line {number}" for number in range(50)))
    server.say("Bye.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("line 49")
        await tui.wait_for_end()
        await tui.scroll_up()
        await tui.wait_until(
            lambda: "line 49" not in tui.screen, "The end is still visible"
        )
        await tui.send("Go on")
        await tui.wait_for("Bye.")
