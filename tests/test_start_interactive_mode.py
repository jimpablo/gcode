"""Start the real gcode command without a prompt. Most tests of the TUI are elsewhere."""

import subprocess

import pytest
from conftest import GCODE, Gcode, provider, read_session
from fake_server import FakeServer
from terminal import Terminal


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
    # The code that leaves the full screen
    assert "\x1b[?1049l" in terminal.output
    lines = read_session(gcode)
    runs = [line for line in lines if line["type"] == "run_start"]
    assert [run["mode"] for run in runs] == ["interactive", "interactive"]
    assert lines[-1]["type"] == "run_end"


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
    assert result.stderr == "Error: Without a prompt, gcode needs a terminal\n"


def test_continue_still_needs_a_prompt(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    terminal = Terminal(gcode, "--continue")

    assert terminal.wait_for_exit() != 0
    assert "\x1b[?1049h" not in terminal.output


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
