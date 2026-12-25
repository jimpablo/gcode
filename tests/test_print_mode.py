"""Ask the real gcode command a question. The fake server plays the model."""

import contextlib
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest
from conftest import Gcode, provider
from fake_server import FakeServer


def test_answers_one_question(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "first-model", "second-model")})
    server.say("你好", "！", thinking="A greeting.")

    result = gcode.run("Say hi")

    assert result.returncode == 0
    assert result.stdout == "你好！\n"
    assert result.stderr == ""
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
    tool_names = [tool["name"] for tool in body["tools"]]
    assert tool_names == ["read", "write", "edit", "bash"]
    assert "\n- read: " in body["system"]
    # A rule that belongs to read, and one that belongs to no tool
    assert "\n- Look at files with your tools" in body["system"]
    assert "\n- Be concise." in body["system"]
    assert str(gcode.project) in body["system"]


def test_prints_only_the_last_reply(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    (gcode.project / "hello.py").write_text('print("Hi")\n', encoding="utf-8")
    server.say("Let me look.", tool_calls=[("read", {"path": "hello.py"})])
    server.say("Let me guess.", tool_calls=[("guess", {})])
    server.say("It prints Hi.")

    result = gcode.run("What does hello.py do?")

    # No tool, no text on the way, and no failed Tool Call
    assert result.returncode == 0
    assert result.stdout == "It prints Hi.\n"
    assert result.stderr == ""
    (tool_result,) = server.requests[2].body["messages"][-1]["content"]
    assert tool_result["is_error"] is True
    assert tool_result["content"] == "Tool guess not found"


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
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")


def test_answer_that_got_too_long_is_an_error(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Once upon a", stop_reason="max_tokens")

    result = gcode.run("Tell me a story")

    assert result.returncode == 1
    # What did arrive can still be useful
    assert result.stdout == "Once upon a\n"
    assert result.stderr.startswith("Error: ")
    assert "maxTokens" in result.stderr


def test_ctrl_c_stops_the_model_halfway(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    never_sent = threading.Event()
    server.say("Hel", never_sent, "lo")

    process = gcode.start("Say hi")
    assert server.is_waiting.wait(timeout=20)
    process.send_signal(signal.SIGINT)
    stdout, stderr = process.communicate(timeout=20)
    never_sent.set()

    assert process.returncode == 130
    assert stdout == ""
    assert stderr == "Stopped.\n"


def open_for_writing(pipe: Path) -> int:
    """Open the named pipe as soon as somebody wants to read it."""
    deadline = time.monotonic() + 20
    while True:
        try:
            return os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            assert time.monotonic() < deadline, "Nobody wants to read the pipe"
            time.sleep(0.01)


def test_ctrl_c_again_ends_gcode_even_when_it_is_stuck(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    # gcode waits for text from this pipe, and cannot do anything else meanwhile
    pipe = gcode.project / "pipe"
    os.mkfifo(pipe)
    server.call_tools(("read", {"path": "pipe"}))

    process = gcode.start("Go")
    writing_end = open_for_writing(pipe)
    try:
        # Two presses are enough, unless one comes just when gcode gets stuck. That one
        # may not count, so press a few more times.
        for _ in range(5):
            process.send_signal(signal.SIGINT)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=0.5)
        assert process.returncode == 130
    finally:
        # If gcode is still there, this lets it go on
        os.close(writing_end)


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
