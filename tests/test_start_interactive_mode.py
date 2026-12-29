"""Start the real gcode command in a terminal. Most tests of the TUI are elsewhere."""

import subprocess

import pytest
from conftest import GCODE, Gcode, asked, provider, read_session, session_path
from fake_server import FakeServer
from terminal import LEFT_FULL_SCREEN, Terminal


def test_gcode_alone_opens_a_conversation(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")
    server.say("Bye.")

    terminal = Terminal(gcode)
    terminal.wait_for("Ask gcode to do something")
    terminal.press("Say hi\r")
    terminal.wait_for("Hello.")
    terminal.press("Say bye\r")
    terminal.wait_for("Bye.")
    terminal.press("\x04")

    assert terminal.wait_for_exit() == 0
    assert LEFT_FULL_SCREEN in terminal.output
    lines = read_session(gcode)
    runs = [line for line in lines if line["type"] == "run_start"]
    assert [run["mode"] for run in runs] == ["interactive", "interactive"]
    assert lines[-1]["type"] == "run_end"


def test_prompt_is_the_first_message_of_a_conversation(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")
    server.say("Bye.")

    terminal = Terminal(gcode, "Say hi")
    terminal.wait_for("Hello.")
    terminal.press("Say bye\r")
    terminal.wait_for("Bye.")
    terminal.press("\x04")

    assert terminal.wait_for_exit() == 0
    assert LEFT_FULL_SCREEN in terminal.output
    assert asked(server) == ["Say hi", "Say bye"]


@pytest.mark.parametrize("option", ["-p", "--print"])
def test_print_option_opens_no_screen(gcode: Gcode, server: FakeServer, option: str):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    terminal = Terminal(gcode, option, "Say hi")

    assert terminal.wait_for_exit() == 0
    assert terminal.output == "Hello.\r\n"
    assert read_session(gcode)[1]["mode"] == "print"


def test_print_option_goes_on_with_the_last_session(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")
    gcode.run("Say hi")
    server.say("Bye.")

    terminal = Terminal(gcode, "-p", "-c", "Say bye")

    assert terminal.wait_for_exit() == 0
    assert terminal.output == "Bye.\r\n"
    assert asked(server) == ["Say hi", "Say bye"]


@pytest.mark.parametrize("missing", ["stdin", "stdout", "stderr"])
def test_prompt_without_a_terminal_opens_no_screen(
    gcode: Gcode, server: FakeServer, missing: str
):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    terminal = Terminal(gcode, "Say hi", without=missing)

    assert terminal.wait_for_exit() == 0
    assert terminal.output == ("" if missing == "stdout" else "Hello.\r\n")
    assert read_session(gcode)[1]["mode"] == "print"


def test_keys_count_in_the_order_they_were_pressed(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    terminal = Terminal(gcode)
    terminal.wait_for("Ask gcode to do something")
    # All at once, as when gcode was busy for a moment. \x03 is Ctrl+C, and \x7f is
    # Backspace.
    terminal.press("abc\x03dex\x7ff\r")
    terminal.wait_for("Hello.")

    assert server.requests[0].body["messages"] == [{"role": "user", "content": "def"}]


def test_new_lines_and_pasted_text_send_nothing(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    terminal = Terminal(gcode)
    terminal.wait_for("Ask gcode to do something")
    # What terminals such as Ghostty and Rex send for Shift+Enter, Ctrl+J and a paste
    terminal.press("a\x1b[13;2ub\nc\x1b[200~d\re\r\x1b[201~f\r")
    terminal.wait_for("Hello.")

    messages = server.requests[0].body["messages"]
    assert messages == [{"role": "user", "content": "a\nb\ncd\ne\nf"}]


def test_model_option_works_without_a_prompt(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "first", "second")})
    server.say("Hello.")

    terminal = Terminal(gcode, "--model", "fake/second")
    terminal.wait_for("fake/second")
    terminal.press("Say hi\r")
    terminal.wait_for("Hello.")

    assert server.requests[0].body["model"] == "second"


def test_config_error_comes_before_the_screen(gcode: Gcode):
    terminal = Terminal(gcode)

    assert terminal.wait_for_exit() == 1
    assert terminal.output.startswith("Error: Cannot use ")
    assert "\x1b" not in terminal.output


@pytest.mark.parametrize("missing", ["stdin", "stdout", "stderr"])
def test_without_a_prompt_gcode_needs_a_terminal(
    gcode: Gcode, server: FakeServer, missing: str
):
    gcode.write_models({"fake": provider(server, "model")})

    terminal = Terminal(gcode, without=missing)

    assert terminal.wait_for_exit() == 1
    if missing != "stderr":
        assert terminal.output.startswith("Error: ")
        assert "terminal" in terminal.output
    assert "\x1b" not in terminal.output


@pytest.mark.parametrize("args", [["-p"], ["-p", ""], [""], ["-c", " "]])
def test_no_prompt_is_an_error_before_the_screen(
    gcode: Gcode, server: FakeServer, args: list[str]
):
    gcode.write_models({"fake": provider(server, "model")})

    terminal = Terminal(gcode, *args)

    assert terminal.wait_for_exit() == 1
    assert terminal.output.startswith("Error: There is no prompt.")
    assert "\x1b" not in terminal.output


def test_closed_stdin_is_no_terminal_either(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    result = subprocess.run(
        ["sh", "-c", f"'{GCODE}' <&-"],
        env=gcode.env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert result.stderr.startswith("Error: There is no prompt.")


@pytest.mark.parametrize("option", ["--continue", "-c"])
def test_continue_opens_the_last_session(gcode: Gcode, server: FakeServer, option: str):
    gcode.write_models({"fake": provider(server, "first", "second", "third")})
    server.say("Hello.")
    gcode.run("--model", "fake/second", "Say hi")
    path = session_path(gcode)
    before = path.read_bytes(), path.stat().st_mtime_ns

    terminal = Terminal(gcode, option)
    terminal.wait_for("Hello.")
    terminal.wait_for("fake/second")
    # Opening it does not change the file
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    server.say("Bye.")
    terminal.press("Say bye\r")
    terminal.wait_for("Bye.")
    terminal.press("\x04")
    assert terminal.wait_for_exit() == 0

    assert server.requests[1].body["model"] == "second"
    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "assistant", "content": [{"type": "text", "text": "Hello."}]},
        {"role": "user", "content": "Say bye"},
    ]
    # The new lines are at the end of the same file
    assert path.read_bytes().startswith(before[0])
    runs = [line for line in read_session(gcode) if line["type"] == "run_start"]
    assert [run["mode"] for run in runs] == ["print", "interactive"]


def test_continue_with_another_model(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "first", "second", "third")})
    server.say("Hello.")
    gcode.run("--model", "fake/second", "Say hi")

    terminal = Terminal(gcode, "--continue", "--model", "fake/third")
    terminal.wait_for("fake/third")
    server.say("Bye.")
    terminal.press("Say bye\r")
    terminal.wait_for("Bye.")

    assert server.requests[1].body["model"] == "third"


def test_continue_with_a_prompt_and_another_model(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "first", "second")})
    server.say("Hello.")
    gcode.run("Say hi")
    server.say("Bye.")

    terminal = Terminal(gcode, "-c", "--model", "fake/second", "Say bye")
    terminal.wait_for("Bye.")
    terminal.press("\x04")

    assert terminal.wait_for_exit() == 0
    assert asked(server) == ["Say hi", "Say bye"]
    assert server.requests[1].body["model"] == "second"
    runs = [line for line in read_session(gcode) if line["type"] == "run_start"]
    assert [run["mode"] for run in runs] == ["print", "interactive"]


def test_session_that_cannot_be_opened_is_an_error_before_the_screen(
    gcode: Gcode, server: FakeServer
):
    def refuse(reason: str) -> None:
        terminal = Terminal(gcode, "--continue")
        assert terminal.wait_for_exit() == 1
        assert terminal.output.startswith("Error: ")
        assert reason in terminal.output
        assert "\x1b" not in terminal.output

    gcode.write_models({"fake": provider(server, "model")})
    refuse("There is no conversation to go on with")

    server.say("Hello.")
    gcode.run("Say hi")
    gcode.write_models({"fake": provider(server, "other")})
    refuse("does not list fake/model")
    no_key = provider(server, "model") | {"apiKey": "$GCODE_TEST_NO_KEY"}
    gcode.write_models({"fake": no_key})
    refuse("GCODE_TEST_NO_KEY is not set")

    path = session_path(gcode)
    saved = path.read_text(encoding="utf-8")
    newer = saved.replace('"version": 1', '"version": 2', 1)
    path.write_text(newer, encoding="utf-8")
    refuse("A newer gcode saved the Session")


def test_print_mode_does_not_load_textual(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    # Python then writes the name of every module that it loads
    gcode.env["PYTHONPROFILEIMPORTTIME"] = "1"
    server.say("Hello.")

    result = gcode.run("Say hi")
    models = gcode.run("models")

    assert result.stdout == "Hello.\n"
    assert models.stdout == "fake/model\n"
    for stderr in (result.stderr, models.stderr):
        assert "gcode.coding_agent.cli" in stderr
        assert "textual" not in stderr
