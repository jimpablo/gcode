"""Ask the real gcode command a question. The fake server plays the model."""

import subprocess
import threading

import pytest
from conftest import Gcode, provider
from fake_server import FakeServer


def test_answers_one_question(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "first-model", "second-model")})
    server.say(
        "你好",
        "！",
        thinking="A greeting.",
        input_tokens=11,
        output_tokens=22,
        cache_read_tokens=33,
        cache_write_tokens=44,
    )

    result = gcode.run("Say hi")

    assert result.returncode == 0
    assert result.stdout == "你好！\n"
    assert result.stderr == (
        "Tokens: 11 input, 22 output, 33 cache read, 44 cache write\n"
    )
    request = server.requests[0]
    assert request.path == "/v1/messages"
    assert request.authorization == "Bearer test-key"
    assert request.body == {
        "model": "first-model",
        "max_tokens": 16384,
        # The next test looks at these two
        "system": request.body["system"],
        "tools": request.body["tools"],
        "messages": [{"role": "user", "content": "Say hi"}],
        "stream": True,
    }


def test_model_knows_the_tools_and_the_folder(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    gcode.run("Say hi")

    body = server.requests[0].body
    assert [tool["name"] for tool in body["tools"]] == ["read"]
    assert "\n- read: " in body["system"]
    # The rule that belongs to read, and one that belongs to no tool
    assert "\n- Look at files with your tools" in body["system"]
    assert "\n- Be concise." in body["system"]
    assert str(gcode.project) in body["system"]


def test_shows_text_while_it_arrives(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    first_part_seen = threading.Event()
    server.say("Hello", first_part_seen, " world")

    process = gcode.start("Say hi")
    assert process.stdout is not None
    # The server sends the rest only after this line has read the first part
    first_part = process.stdout.read(len("Hello"))
    first_part_seen.set()
    rest, _ = process.communicate(timeout=30)

    assert first_part == "Hello"
    assert rest == " world\n"


def test_text_does_not_end_in_blank_lines(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    read_call = ("read", {"path": "hello.py"})
    server.say("\n\n", tool_calls=[read_call])
    server.say("Once more.\n\n", tool_calls=[read_call])
    server.say("One\n", "\nTwo\n")

    result = gcode.run("Go")

    assert result.stdout == "Once more.\nOne\n\nTwo\n"


def test_shows_a_tool_that_does_not_exist(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("guess", {"path": "hello.py"}))
    server.say("I can only read.")

    result = gcode.run("Go")

    assert result.returncode == 0
    assert result.stdout == "I can only read.\n"
    assert result.stderr.startswith("guess ")
    assert "failed: Tool guess not found\n" in result.stderr


def test_model_error_goes_to_stderr(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(401, "this key is not valid")

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert result.stdout == ""
    assert "this key is not valid" in result.stderr
    assert "Traceback" not in result.stderr


def test_answer_cut_off_halfway_is_an_error(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hel", cut_off=True)

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert result.stdout == "Hel\n"
    assert result.stderr.startswith("Error: ")


def test_model_option_splits_at_the_first_slash(gcode: Gcode, server: FakeServer):
    gateway = provider(server, "small", "team/big")
    gateway["models"][1]["maxTokens"] = 500
    gcode.write_models({"other": provider(server, "small"), "gateway": gateway})
    server.say("Hello")

    result = gcode.run("--model", "gateway/team/big", "Say hi")

    assert result.returncode == 0
    request = server.requests[0]
    assert request.body["model"] == "team/big"
    assert request.body["max_tokens"] == 500


def test_api_key_can_come_from_an_environment_variable(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model") | {"apiKey": "$MY_KEY"}})
    gcode.env["MY_KEY"] = "key-from-env"
    server.say("Hello")

    result = gcode.run("Say hi")

    assert result.returncode == 0
    request = server.requests[0]
    assert request.authorization == "Bearer key-from-env"


def test_settings_live_in_the_home_folder_by_default(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    gcode.settings.rename(gcode.project / ".gcode")
    del gcode.env["GCODE_HOME"]
    gcode.env["HOME"] = str(gcode.project)
    server.say("Hello")

    result = gcode.run("Say hi")

    assert result.returncode == 0


def assert_stopped_before_asking(
    result: subprocess.CompletedProcess[str], server: FakeServer
) -> None:
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    # A token count would mean that a Run started
    assert "Tokens:" not in result.stderr
    assert server.requests == []


def test_missing_config_never_reaches_the_model(gcode: Gcode, server: FakeServer):
    assert_stopped_before_asking(gcode.run("Say hi"), server)


def test_incomplete_config_never_reaches_the_model(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": {"apiKey": "test-key"}})

    result = gcode.run("Say hi")

    assert_stopped_before_asking(result, server)
    assert "test-key" not in result.stderr


def test_config_without_models_never_reaches_the_model(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server)})

    assert_stopped_before_asking(gcode.run("Say hi"), server)


def test_unknown_model_never_reaches_the_model(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    result = gcode.run("--model", "fake/missing", "Say hi")

    assert_stopped_before_asking(result, server)


def test_unset_api_key_never_reaches_the_model(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model") | {"apiKey": "$MY_KEY"}})

    assert_stopped_before_asking(gcode.run("Say hi"), server)


@pytest.mark.parametrize(
    "bad_value",
    [
        {"baseUrl": ""},
        {"apiKey": ""},
        {"models": [{"id": ""}]},
        {"models": [{"id": "model", "maxTokens": 0}]},
    ],
)
def test_impossible_value_never_reaches_the_model(
    gcode: Gcode, server: FakeServer, bad_value: dict
):
    gcode.write_models({"fake": provider(server, "model") | bad_value})

    assert_stopped_before_asking(gcode.run("Say hi"), server)
