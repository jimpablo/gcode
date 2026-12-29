"""Run the real gcode command like a user does, and check what the user sees."""

import pytest
from conftest import Gcode, asked, provider, read_session
from fake_server import FakeServer
from terminal import Terminal

HELP = """\
Usage: gcode [options] [command] [prompt]

gcode - starts an interactive session by default, use -p/--print for
non-interactive output

Arguments:
  prompt             Your prompt

Options:
  -p, --print        Print response and exit (useful for pipes)
  -c, --continue     Continue the most recent conversation in this folder
  -r, --resume [id]  Resume a conversation by ID, or pick one from a list
  --model <model>    Model for the current session (see "gcode models")
  --effort <level>   Effort level (low, medium, high, xhigh, max)
  -v, --version      Output the version number
  -h, --help         Display help

Commands:
  models             List your models
"""


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_shows_its_help(gcode: Gcode, option: str):
    result = gcode.run(option)

    assert result.returncode == 0
    assert result.stdout == HELP
    assert result.stderr == ""


def test_help_fits_the_terminal_and_has_no_colors(gcode: Gcode):
    # This terminal has 100 columns. Without a terminal, gcode takes 80.
    terminal = Terminal(gcode, "--help")

    assert terminal.wait_for_exit() == 0
    one_line = HELP.replace(
        "--print for\nnon-interactive", "--print for non-interactive"
    )
    assert terminal.output == one_line.replace("\n", "\r\n")


def test_wrong_option_shows_the_short_usage_without_colors(gcode: Gcode):
    terminal = Terminal(gcode, "--nope")

    assert terminal.wait_for_exit() == 2
    assert terminal.output == (
        "Usage: gcode [options] [command] [prompt]\r\n"
        "gcode: error: unrecognized arguments: --nope\r\n"
    )


@pytest.mark.parametrize("option", ["-v", "--version"])
def test_shows_its_version(gcode: Gcode, option: str):
    # There is no models.json
    result = gcode.run(option)

    assert result.returncode == 0
    assert result.stdout == "gcode 0.1.0\n"
    assert result.stderr == ""


def test_models_lists_every_model(gcode: Gcode, server: FakeServer):
    # The key is not set: a list needs no key, and must not ask the provider
    gateway = provider(server, "team/big", "small") | {"apiKey": "$MY_KEY"}
    gcode.write_models({"gateway": gateway, "other": provider(server, "small")})

    result = gcode.run("models")

    assert result.returncode == 0
    assert result.stdout == "gateway/team/big\ngateway/small\nother/small\n"
    assert result.stderr == ""
    assert server.requests == []


def test_every_listed_model_can_be_chosen(gcode: Gcode, server: FakeServer):
    gcode.write_models(
        {
            "gateway": provider(server, "team/big", "small") | {"apiKey": "key-1"},
            "other": provider(server, "small") | {"apiKey": "key-2"},
        }
    )

    for name in gcode.run("models").stdout.splitlines():
        server.say("Hello")
        assert gcode.run("--model", name, "Say hi").returncode == 0

    asked = [
        (request.authorization, request.body["model"]) for request in server.requests
    ]
    assert asked == [
        ("Bearer key-1", "team/big"),
        ("Bearer key-1", "small"),
        ("Bearer key-2", "small"),
    ]


def test_prompt_can_start_with_the_word_models(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("A list.")

    result = gcode.run("models 是什么意思")

    assert result.returncode == 0
    assert result.stdout == "A list.\n"


def test_models_is_a_prompt_with_the_print_option(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Which ones?")

    result = gcode.run("-p", "models")

    assert result.returncode == 0
    assert result.stdout == "Which ones?\n"
    assert asked(server) == ["models"]


@pytest.mark.parametrize(
    "args", [["-p"], ["-p", ""], [" \n\t"], ["--continue", ""], ["-p", "-c"]]
)
def test_no_prompt_is_an_error_and_never_reaches_the_model(
    gcode: Gcode, server: FakeServer, args: list[str]
):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")
    gcode.run("Say hi")
    before = read_session(gcode)

    result = gcode.run(*args)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: There is no prompt.")
    assert result.stderr.count("\n") == 1
    assert len(server.requests) == 1
    assert read_session(gcode) == before
