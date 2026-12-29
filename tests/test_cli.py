"""Run the real gcode command like a user does, and check what the user sees."""

import pytest
from conftest import CHECKOUT, Gcode, asked, git, provider, read_session
from fake_server import FakeServer


def test_help_shows_usage(gcode: Gcode):
    result = gcode.run("--help")

    assert result.returncode == 0
    assert "usage: gcode" in result.stdout
    assert "gcode models" in result.stdout


@pytest.mark.parametrize("option", ["-v", "--version"])
def test_version_names_the_commit(gcode: Gcode, option: str):
    commit = git(CHECKOUT, "rev-parse", "HEAD")

    # There is no models.json
    result = gcode.run(option)

    assert result.returncode == 0
    assert result.stdout == f"gcode 0.1.0 ({commit[:7]})\n"
    assert result.stderr == ""


def test_version_without_a_commit(gcode: Gcode):
    # No git can be found here
    gcode.env["PATH"] = str(gcode.home)

    result = gcode.run("--version")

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
