"""The list of commands and Skills that opens with "/". The fake server plays the model."""

import threading

import pytest
from conftest import (
    Gcode,
    OpenTui,
    asked,
    read_session,
    save_session,
    write_skill,
)
from fake_server import FakeServer
from tui import Tui


def rows(tui: Tui) -> list[str]:
    """What the list above the input shows, from top to bottom."""
    lines = tui.lines[: tui.top_of_input]
    return [line.strip() for line in lines if line.startswith("  /")]


def names(tui: Tui) -> list[str]:
    """The same without the few words about each."""
    return [row.split()[0] for row in rows(tui)]


def write_skills(gcode: Gcode) -> None:
    """Create two Skills. The model does not know about the second one."""
    skills = gcode.project / ".agents" / "skills"
    write_skill(skills / "release-notes", "---\ndescription: Write notes.\n---\nLog.\n")
    write_skill(
        skills / "review",
        "---\ndescription: |\n  Look for [bold]bugs.\n  Be strict.\n"
        "disable-model-invocation: true\n---\nRead it.\n",
    )


async def test_slash_lists_all_commands_and_skills(open_tui: OpenTui, gcode: Gcode):
    write_skills(gcode)

    async with open_tui() as tui:
        await tui.type("/")
        await tui.wait_for("Up and Down to choose, Enter to pick, Esc to leave")

        assert rows(tui) == [
            "/new                   Start an empty conversation",
            "/resume                Go on with an old conversation",
            "/model                 Pick another model",
            "/effort                Say how hard the model should think",
            "/quit                  Leave gcode",
            "/skill:release-notes   Write notes.",
            "/skill:review          Look for [bold]bugs. Be strict.",
        ]


async def test_list_gets_shorter_with_every_letter(open_tui: OpenTui, gcode: Gcode):
    write_skills(gcode)

    async with open_tui() as tui:
        await tui.type("/re")
        assert rows(tui) == [
            "/resume                Go on with an old conversation",
            "/skill:release-notes   Write notes.",
            "/skill:review          Look for [bold]bugs. Be strict.",
        ]
        await tui.type("v")
        assert names(tui) == ["/skill:review"]
        # No name starts with this, so there is no list
        await tui.type("x")
        assert names(tui) == []
        await tui.press("backspace", "backspace")
        assert names(tui) == ["/resume", "/skill:release-notes", "/skill:review"]
        await tui.press("backspace", "backspace")
        await tui.type("skill:rel")
        assert names(tui) == ["/skill:release-notes"]
        # A second word is not part of the name
        await tui.type(" ")
        assert names(tui) == []


async def test_enter_carries_out_the_picked_command(
    open_tui: OpenTui, server: FakeServer
):
    server.say("Hello.")

    async with open_tui() as tui:
        await tui.send("Hi")
        await tui.wait_for("Hello.")
        await tui.wait_for_end()
        # Down to /resume and back up to /new
        await tui.type("/")
        await tui.press("down", "up", "enter")
        await tui.wait_until(lambda: tui.talk == [], "The screen is not empty")
        await tui.type("/")
        await tui.press("down", "down", "down", "down", "enter")
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")

    assert len(server.requests) == 1


async def test_enter_sends_the_picked_skill_at_once(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    write_skills(gcode)
    server.say("Three bugs.")

    async with open_tui() as tui:
        await tui.type("/re")
        await tui.press("down", "down", "enter")
        await tui.wait_for("Three bugs.")
        await tui.wait_for_end()
        assert tui.talk == ["> /skill:review", "Three bugs."]
        assert names(tui) == []

    (message,) = asked(server)
    assert message.startswith('<skill name="review" ')


async def test_tab_only_writes_the_picked_one_into_the_input(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    write_skills(gcode)
    server.say("Three bugs.")

    async with open_tui() as tui:
        await tui.type("/re")
        await tui.press("down", "down", "tab")
        assert names(tui) == []
        await tui.type("only a.py")
        assert "  /skill:review only a.py" in tui.lines
        assert server.requests == []
        await tui.press("enter")
        await tui.wait_for("Three bugs.")
        await tui.wait_for_end()
        assert tui.talk == ["> /skill:review only a.py", "Three bugs."]

    (message,) = asked(server)
    assert message.endswith("</skill>\n\nonly a.py")


async def test_tab_writes_a_command_that_enter_carries_out(open_tui: OpenTui):
    async with open_tui() as tui:
        await tui.type("/q")
        await tui.press("tab")
        assert "  /quit" in tui.lines
        await tui.press("enter")
        await tui.wait_until(lambda: not tui.is_open, "gcode is still open")


async def test_the_exact_name_is_on_top(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    """Or Enter would send another Skill than the one that the user has typed."""
    skill = "---\ndescription: Read the code.\n---\nRead.\n"
    # The Skills of the project come before the ones of the user
    write_skill(gcode.project / ".agents" / "skills" / "review-pr", skill)
    write_skill(gcode.home / ".agents" / "skills" / "review", skill)
    server.say("Three bugs.")

    async with open_tui() as tui:
        await tui.type("/skill:revie")
        assert names(tui) == ["/skill:review-pr", "/skill:review"]
        await tui.type("w")
        assert names(tui) == ["/skill:review", "/skill:review-pr"]
        await tui.press("ctrl+c", "ctrl+c")
        await tui.type("/review")
        assert names(tui) == ["/skill:review", "/skill:review-pr"]
        await tui.press("enter")
        await tui.wait_for("Three bugs.")
        await tui.wait_for_end()
        assert tui.talk == ["> /skill:review", "Three bugs."]


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_leaving_the_list_keeps_the_text(open_tui: OpenTui, key: str):
    async with open_tui() as tui:
        await tui.type("/re")
        await tui.press(key)
        assert names(tui) == []
        assert "  /re" in tui.lines
        # Enter is for the text again
        await tui.press("enter")
        await tui.wait_for("Error: Unknown command /re. Commands: /new, /resume, ")


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_leaving_the_list_does_not_stop_the_run(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer, key: str
):
    end = threading.Event()
    server.say("Hel", end, "lo")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.type("/")
        assert names(tui) == ["/new", "/resume", "/model", "/effort", "/quit"]
        await tui.press(key)
        assert names(tui) == []
        end.set()
        await tui.wait_for("Hello")
        await tui.wait_for_end()

    assert read_session(gcode)[-1]["stop_reason"] == "stop"


async def test_picking_during_a_run(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    write_skills(gcode)
    end = threading.Event()
    server.say("Hel", end, "lo")
    server.say("Three bugs.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.type("/")
        await tui.press("enter")
        error = "Error: Stop gcode with Esc first, then type /new again"
        await tui.wait_for(error)
        await tui.type("/rev")
        await tui.press("enter")
        await tui.wait_for('Waiting: "/skill:review"')
        end.set()
        await tui.wait_for("Three bugs.")
        await tui.wait_for_end()

    assert len(asked(server)) == 2
    assert asked(server)[1].startswith('<skill name="review" ')


@pytest.mark.parametrize("path", ["/Users/me", "/new/a.py"])
async def test_path_goes_to_the_model_as_typed(
    open_tui: OpenTui, server: FakeServer, path: str
):
    server.say("I see.")

    async with open_tui() as tui:
        await tui.type(path)
        assert "Enter to pick" not in tui.screen
        await tui.press("enter")
        await tui.wait_for("I see.")

    assert asked(server) == [path]


async def test_pasted_text_opens_no_list(open_tui: OpenTui):
    async with open_tui() as tui:
        await tui.paste("/resume")
        assert names(tui) == []
        # Cut it, and paste it with a key. gcode has its own clipboard for this.
        await tui.press("ctrl+x")
        assert "  /resume" not in tui.lines
        await tui.press("ctrl+v")
        assert "  /resume" in tui.lines
        assert names(tui) == []


@pytest.mark.parametrize("key", ["left", "up", "down", "end", "tab"])
async def test_only_a_change_of_the_text_opens_the_list(open_tui: OpenTui, key: str):
    async with open_tui() as tui:
        await tui.paste("/re")
        await tui.press(key)
        assert names(tui) == []
        await tui.press("ctrl+c")
        await tui.type("/re")
        await tui.press("escape", key)
        assert names(tui) == []
        await tui.press("end", "backspace")
        assert names(tui) == ["/resume"]


async def test_new_and_resume_list_the_skills_of_that_moment(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    save_session(gcode, server, "Old question")
    skills = gcode.project / ".agents" / "skills"
    text = "---\ndescription: Added later.\n---\n"

    async with open_tui() as tui:
        write_skill(skills / "one", text)
        await tui.type("/skill")
        assert names(tui) == []
        await tui.press("ctrl+c")
        await tui.send("/new")
        await tui.type("/skill")
        assert names(tui) == ["/skill:one"]
        await tui.press("escape", "ctrl+c")

        write_skill(skills / "two", text)
        await tui.type("/res")
        await tui.press("enter")
        await tui.wait_for("Old question")
        await tui.press("enter")
        await tui.wait_for("> Old question")
        await tui.type("/skill")
        assert names(tui) == ["/skill:one", "/skill:two"]


async def test_message_that_comes_back_closes_the_list(
    open_tui: OpenTui, server: FakeServer
):
    """Or Enter would take the entry, and throw the message away."""
    end = threading.Event()
    server.say("Hel", end)
    server.fail(401, "wrong key")
    server.say("With tabs now.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        # This one goes into the request that fails, and the next one comes back
        await tui.send("first")
        await tui.send("use tabs")
        await tui.wait_for('Waiting: "use tabs"')
        await tui.type("/re")
        assert names(tui) == ["/resume"]
        end.set()
        await tui.wait_for("wrong key")
        await tui.wait_for_end()
        await tui.wait_until(
            lambda: "Waiting:" not in tui.screen, "The message still waits"
        )
        assert names(tui) == []
        await tui.press("enter")
        await tui.wait_for("With tabs now.")

    assert asked(server)[-1] == "use tabs\n\n/re"
