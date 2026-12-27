"""A request to the model fails, and the real gcode command asks again."""

from conftest import Gcode, provider, read_session
from fake_server import FakeServer


def test_run_survives_a_lost_connection(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("bash", {"command": "echo done >> first.txt"}))
    server.say(
        "Now I will r",
        tool_calls=[("bash", {"command": "echo done >> second.txt"})],
        input_tokens=11,
        breaks=True,
    )
    server.say("Fixed.")

    # The only test that really waits for 2 seconds
    result = gcode.run("Fix it")

    assert result.returncode == 0
    assert result.stdout == "Fixed.\n"
    assert result.stderr == ""
    # The first tool ran once, and the one in the broken reply never did
    (file,) = gcode.project.iterdir()
    assert file.name == "first.txt"
    assert file.read_text(encoding="utf-8") == "done\n"
    # Nothing of the broken reply is in the next request
    assert server.requests[2].body == server.requests[1].body
    # The Session has it, with all that is known about it
    messages = [line["message"] for line in read_session(gcode) if "message" in line]
    broken, reply = messages[-2:]
    assert broken["content"][0]["text"] == "Now I will r"
    assert broken["stop_reason"] == "error"
    assert broken["error_message"]
    assert broken["usage"]["input"] == 11
    assert broken["started_at"]
    assert broken["duration_ms"] is not None
    assert broken["retries"] == 0
    assert reply["content"][0]["text"] == "Fixed."
    assert reply["retries"] == 1


def test_busy_server_is_asked_again(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(529, "Overloaded")
    server.say("Hello")

    result = gcode.run("Say hi")

    assert result.returncode == 0
    assert result.stdout == "Hello\n"
    assert result.stderr == ""
    assert server.requests[1] == server.requests[0]


def test_run_ends_at_once_when_the_server_asks_for_a_long_wait(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(429, "5-hour limit reached", {"retry-after": "5430"})

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert result.stdout == ""
    assert "5-hour limit reached" in result.stderr
    assert result.stderr.endswith("(the server asks to wait 1 h 31 min)\n")


def test_run_ends_after_four_failures(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    for _ in range(4):
        server.fail(529, "Overloaded")

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    assert "Overloaded" in result.stderr
    assert result.stderr.endswith("(gcode asked 4 times)\n")
    lines = read_session(gcode)
    assert [line["type"] for line in lines] == [
        "session",
        "run_start",
        "context",
        *["message"] * 5,
        "run_end",
    ]
    assert [line["message"]["retries"] for line in lines[4:8]] == [0, 1, 2, 3]
    assert lines[-1]["stop_reason"] == "error"
    assert lines[-1]["error"].endswith("(gcode asked 4 times)")

    server.say("Hello")
    result = gcode.run("--continue", "Try again")

    assert result.stdout == "Hello\n"
    assert server.requests[-1].body["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "user", "content": "Try again"},
    ]
