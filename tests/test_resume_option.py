"""Go back to an old Session with gcode -r. The fake server plays the model."""

from pathlib import Path

import pytest
from conftest import (
    Gcode,
    OpenTui,
    asked,
    assert_refused,
    provider,
    read_lines,
    save_session,
    session_path,
)
from fake_server import FakeServer
from terminal import CODES, LEFT_FULL_SCREEN, Terminal


@pytest.mark.parametrize("option", ["-r", "--resume"])
def test_goes_on_with_the_session_of_this_id(
    gcode: Gcode, server: FakeServer, option: str
):
    gcode.write_models({"fake": provider(server, "small", "big")})
    old = save_session(gcode, server, "The old one", "Hello.", "--model", "fake/big")
    last = save_session(gcode, server, "The last one")
    last_bytes = last.read_bytes()
    session_id = read_lines(old)[0]["id"]
    server.say("Bye.")

    result = gcode.run("-p", option, session_id, "Go on")

    assert result.returncode == 0
    assert result.stdout == "Bye.\n"
    assert result.stderr == ""
    assert asked(server) == ["The old one", "Go on"]
    assert server.requests[-1].body["model"] == "big"
    runs = [line for line in read_lines(old) if line["type"] == "run_start"]
    assert len(runs) == 2
    assert last.read_bytes() == last_bytes


def test_needs_the_complete_id_of_a_session_of_this_folder(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    assert_refused(gcode.run("-p", "-r", "af67620e", "Go on"), '"af67620e"')

    # The Sessions of these two are saved in the same place
    ids = []
    for name in ("work/shop", "work-shop"):
        gcode.cwd = gcode.project / name
        gcode.cwd.mkdir(parents=True)
        ids.append(read_lines(save_session(gcode, server, "Say hi"))[0]["id"])
    assert len(list(gcode.settings.glob("sessions/*"))) == 1
    other, own = ids

    # A script can pass an empty one by mistake
    for wrong in (other, own[:-1], own + "0", own.upper() + "*", "*", ""):
        result = gcode.run("-p", "-r", wrong, "Go on")
        assert_refused(result, f'"{wrong}" in {gcode.cwd}')

    server.say("Bye.")
    assert gcode.run("-p", "-r", own, "Go on").stdout == "Bye.\n"


@pytest.mark.parametrize(
    "args", [["-r"], ["-p", "-r"], ["-r", "-p", "Go on"], ["Go on", "-r"]]
)
def test_print_mode_needs_an_id(gcode: Gcode, server: FakeServer, args: list[str]):
    gcode.write_models({"fake": provider(server, "model")})
    save_session(gcode, server, "Say hi")

    # Without a terminal, gcode does the same as with -p
    result = gcode.run(*args, stdin=b"Some text")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "gcode: error: -r needs an ID" in result.stderr
    assert len(server.requests) == 1


@pytest.mark.parametrize("args", [["Go on", "-r"], ["", "--resume"], ["-p", "-r"]])
def test_list_cannot_open_with_a_prompt_or_in_print_mode(
    gcode: Gcode, server: FakeServer, args: list[str]
):
    gcode.write_models({"fake": provider(server, "model")})
    save_session(gcode, server, "Say hi")

    terminal = Terminal(gcode, *args)

    assert terminal.wait_for_exit() == 2
    assert "gcode: error: -r needs an ID" in terminal.output
    assert "\x1b" not in terminal.output
    assert len(server.requests) == 1


@pytest.mark.parametrize("resume", [["-r"], ["-r", "af67620e"]])
def test_continue_and_resume_exclude_each_other(
    gcode: Gcode, server: FakeServer, resume: list[str]
):
    gcode.write_models({"fake": provider(server, "model")})
    save_session(gcode, server, "Say hi")

    result = gcode.run("-p", "Go on", "-c", *resume)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "-r/--resume: not allowed with argument -c/--continue" in result.stderr
    assert len(server.requests) == 1


@pytest.mark.parametrize("option", ["-r", "--resume"])
def test_opens_with_the_list_of_old_sessions(
    gcode: Gcode, server: FakeServer, option: str
):
    gcode.write_models({"fake": provider(server, "model")})
    save_session(gcode, server, "The old one", "Hello.")
    server.say("Bye.")

    terminal = Terminal(gcode, option)
    terminal.wait_for("Up and Down to choose, Enter to pick, Esc to leave")
    terminal.wait_for("The old one")
    terminal.press("\r")
    terminal.wait_for("Hello.")
    terminal.press("Go on\r")
    terminal.wait_for("Bye.")
    terminal.press("\x04")

    assert terminal.wait_for_exit() == 0
    assert asked(server) == ["The old one", "Go on"]


def test_list_needs_an_old_session(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    terminal = Terminal(gcode, "-r")

    assert terminal.wait_for_exit() == 1
    assert terminal.output.startswith("Error: There is no conversation to go back to")
    assert "\x1b" not in terminal.output


def resume_hint(path: Path) -> str:
    """What gcode prints below the closed screen, as a terminal shows it."""
    session_id = read_lines(path)[0]["id"]
    return f"To resume this conversation:\r\ngcode -r {session_id}\r\n"


def after_the_screen(terminal: Terminal) -> str:
    """What gcode has written since it left the full screen, without the codes."""
    _, after = terminal.output.split(LEFT_FULL_SCREEN)
    return CODES.sub("", after)


def test_opens_the_session_of_this_id_and_says_how_to_come_back(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "small", "big")})
    old = save_session(gcode, server, "The old one", "Hello.", "--model", "fake/big")
    save_session(gcode, server, "The last one")
    server.say("Bye.")

    terminal = Terminal(gcode, "-r", read_lines(old)[0]["id"], "Go on")
    terminal.wait_for("Hello.")
    terminal.wait_for("fake/big")
    terminal.wait_for("Bye.")
    terminal.press("/quit\r")

    assert terminal.wait_for_exit() == 0
    assert asked(server) == ["The old one", "Go on"]
    assert server.requests[-1].body["model"] == "big"
    assert after_the_screen(terminal) == resume_hint(old)


def test_leaving_names_the_picked_session(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    old = save_session(gcode, server, "The old one")
    last = save_session(gcode, server, "The last one", "Hi there.")

    terminal = Terminal(gcode, "-r", read_lines(last)[0]["id"])
    terminal.wait_for("Hi there.")
    # \x1b[B is the Down key
    terminal.press("/resume\r\x1b[B\r/quit\r")

    assert terminal.wait_for_exit() == 0
    assert after_the_screen(terminal) == resume_hint(old)


def test_leaving_names_the_new_session(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    old = save_session(gcode, server, "The old one", "Hello.")
    server.say("Hi there.")

    terminal = Terminal(gcode, "-c")
    terminal.wait_for("Hello.")
    terminal.press("/new\rSomething new\r")
    terminal.wait_for("Hi there.")
    terminal.press("/quit\r")

    assert terminal.wait_for_exit() == 0
    (new,) = set(old.parent.glob("*.jsonl")) - {old}
    assert after_the_screen(terminal) == resume_hint(new)


def test_leaving_says_nothing_about_a_session_without_a_run(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    save_session(gcode, server, "The old one", "Hello.")

    terminal = Terminal(gcode, "-c")
    terminal.wait_for("Hello.")
    terminal.press("/new\r/quit\r")

    assert terminal.wait_for_exit() == 0
    assert after_the_screen(terminal) == ""


async def test_escape_in_the_list_leaves_a_new_conversation(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    old = save_session(gcode, server, "The old one")
    old_bytes = old.read_bytes()

    # This is how gcode -r starts
    async with open_tui("/resume") as tui:
        await tui.wait_for("Enter to pick, Esc to leave")
        assert "The old one" in tui.screen
        await tui.press("escape")
        await tui.wait_until(lambda: "The old one" not in tui.screen, "A closed list")
        assert tui.talk == []
        assert session_path(gcode) == old
        server.say("Hello again.")
        await tui.send("Something new")
        await tui.wait_for("Hello again.")

    assert asked(server) == ["Something new"]
    assert old.read_bytes() == old_bytes
