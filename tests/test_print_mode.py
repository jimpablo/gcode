"""Ask the real gcode command a question. The fake server plays the model."""

import subprocess
import threading

from conftest import Gcode
from fake_server import FakeServer


def provider(server: FakeServer, *model_ids: str) -> dict:
    """A models.json entry for a provider that lives at the fake server."""
    return {
        "baseUrl": server.url,
        "api": "anthropic-messages",
        "apiKey": "test-key",
        "models": [{"id": model_id} for model_id in model_ids],
    }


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
    [request] = server.requests
    assert request.path == "/v1/messages"
    assert request.authorization == "Bearer test-key"
    assert request.body == {
        "model": "first-model",
        "max_tokens": 16384,
        "messages": [{"role": "user", "content": "Say hi"}],
        "stream": True,
    }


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
    [request] = server.requests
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
    [request] = server.requests
    assert request.authorization == "Bearer key-from-env"


def test_settings_live_in_the_home_folder_by_default(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    gcode.home.rename(gcode.project / ".gcode")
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
