"""Look at the Session that the real gcode saves. The fake server plays the model."""

import json
import os
import re
import resource
import signal
import stat
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import Gcode, provider, use_tool, wait_for_text
from fake_server import FakeServer

# Where the gcode under test comes from
CHECKOUT = Path(__file__).parents[1]


def session_path(gcode: Gcode) -> Path:
    """Find the file of the only Session."""
    (path,) = (gcode.settings / "sessions").glob("*/*")
    return path


def read_session(gcode: Gcode) -> list[dict[str, Any]]:
    """Read all lines of the only Session."""
    # Not splitlines(): that also splits at characters that can be inside a message
    lines = session_path(gcode).read_text(encoding="utf-8").split("\n")
    assert lines.pop() == "", "The last line is not complete"
    return [json.loads(line) for line in lines]


def without_ids(line: dict[str, Any]) -> dict[str, Any]:
    """Leave out what is different each time."""
    return {
        name: value
        for name, value in line.items()
        if name not in ("id", "parent_id", "timestamp")
    }


def without_times(message: dict[str, Any]) -> dict[str, Any]:
    """Leave out the times, which other tests look at."""
    times = ("started_at", "duration_ms", "time_to_first_token_ms")
    return {name: value for name, value in message.items() if name not in times}


def git(folder: Path, *args: str) -> str:
    """Run git without the user's own settings, and return what it prints."""
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=folder,
        env={"HOME": str(folder)},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_saves_every_step_of_a_run(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "team/model")})
    (gcode.project / "hello.py").write_text('print("Hi")\n', encoding="utf-8")
    server.say(
        "Let me look.",
        thinking="Which file?",
        signature="signed",
        tool_calls=[("read", {"path": "hello.py"})],
        input_tokens=10,
        output_tokens=5,
    )
    server.say("它打印 Hi。")

    result = gcode.run("What does hello.py do?")

    assert result.returncode == 0
    assert result.stdout == "它打印 Hi。\n"
    assert result.stderr == ""
    session, run_start, context, *messages, run_end = read_session(gcode)
    assert session["type"] == "session"
    assert session["version"] == 1
    assert session["cwd"] == str(gcode.project)
    assert session["os"]
    assert without_ids(run_start) == {
        "type": "run_start",
        "mode": "print",
        "provider": "fake",
        "model": "team/model",
        "max_tokens": 16384,
        "gcode": {"version": "0.1.0", "commit": git(CHECKOUT, "rev-parse", "HEAD")},
        # The tests run in a temporary folder, outside any git project
        "git": None,
    }
    # The model got exactly this, only with other names around it
    request = server.requests[0].body
    assert without_ids(context) == {
        "type": "context",
        "system_prompt": request["system"],
        "tools": [
            {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["input_schema"],
            }
            for tool in request["tools"]
        ],
    }
    assert [line["type"] for line in messages] == ["message"] * 4
    user, first_reply, tool_result, last_reply = [line["message"] for line in messages]
    assert user == {"role": "user", "content": "What does hello.py do?"}
    assert without_times(first_reply) == {
        "role": "assistant",
        "content": [
            {
                "type": "thinking",
                "thinking": "Which file?",
                "signature": "signed",
                "redacted": False,
            },
            {"type": "text", "text": "Let me look."},
            {
                "type": "toolCall",
                "id": "call_1",
                "name": "read",
                "arguments": {"path": "hello.py"},
                "arguments_error": None,
            },
        ],
        "provider": "fake",
        "api": "anthropic-messages",
        "model": "team/model",
        "response_model": "fake",
        "response_id": "msg_fake",
        "retries": 0,
        "usage": {"input": 10, "output": 5, "cache_read": 0, "cache_write": 0},
        "stop_reason": "toolUse",
        "error_message": None,
    }
    (sent_result,) = server.requests[1].body["messages"][-1]["content"]
    assert without_times(tool_result) == {
        "role": "toolResult",
        "tool_call_id": "call_1",
        "tool_name": "read",
        "content": sent_result["content"],
        "is_error": False,
    }
    assert last_reply["content"] == [{"type": "text", "text": "它打印 Hi。"}]
    assert last_reply["stop_reason"] == "stop"
    assert without_ids(run_end) == {
        "type": "run_end",
        "stop_reason": "stop",
        "error": None,
    }


def commit_project(gcode: Gcode) -> str:
    """Make the project folder a git project with one file, and return its commit."""
    (gcode.project / "hello.py").write_text('print("Hi")\n', encoding="utf-8")
    git(gcode.project, "init", "-b", "main")
    git(gcode.project, "add", ".")
    git(gcode.project, "commit", "-m", "Start")
    return git(gcode.project, "rev-parse", "HEAD")


def run_start_after(gcode: Gcode, server: FakeServer) -> dict[str, Any]:
    """Let gcode answer one question, and return the first line about its Run."""
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    result = gcode.run("Say hi")

    # Whatever git says, the user does not see it
    assert result.returncode == 0
    assert result.stdout == "Hello\n"
    assert result.stderr == ""
    return read_session(gcode)[1]


@pytest.mark.parametrize(
    ("changed_file", "dirty"), [(None, False), ("hello.py", True), ("new.py", True)]
)
def test_says_which_code_it_worked_on(
    gcode: Gcode, server: FakeServer, changed_file: str | None, dirty: bool
):
    commit = commit_project(gcode)
    if changed_file:
        (gcode.project / changed_file).write_text("print()\n", encoding="utf-8")
    # The change is outside this folder, but in the same project
    gcode.cwd = gcode.project / "docs"
    gcode.cwd.mkdir()

    run_start = run_start_after(gcode, server)

    assert run_start["git"] == {"commit": commit, "branch": "main", "dirty": dirty}


def test_git_project_without_a_commit(gcode: Gcode, server: FakeServer):
    git(gcode.project, "init", "-b", "main")
    # git can take the name of this file for a commit
    (gcode.project / "HEAD").touch()

    run_start = run_start_after(gcode, server)

    assert run_start["git"] == {"commit": None, "branch": "main", "dirty": True}


def test_git_project_without_a_branch(gcode: Gcode, server: FakeServer):
    commit = commit_project(gcode)
    git(gcode.project, "checkout", "--detach")

    run_start = run_start_after(gcode, server)

    assert run_start["git"] == {"commit": commit, "branch": None, "dirty": False}


def test_works_without_git_on_the_computer(gcode: Gcode, server: FakeServer):
    commit_project(gcode)
    # Nothing can be found here
    gcode.env["PATH"] = str(gcode.home)

    run_start = run_start_after(gcode, server)

    assert run_start["git"] is None
    assert run_start["gcode"] == {"version": "0.1.0", "commit": None}


def test_knows_its_own_commit_inside_a_git_hook(gcode: Gcode, server: FakeServer):
    commit = commit_project(gcode)
    # git sets this for the programs that it starts
    gcode.env["GIT_DIR"] = str(gcode.project / ".git")

    run_start = run_start_after(gcode, server)

    assert run_start["git"]["commit"] == commit
    assert run_start["gcode"]["commit"] == git(CHECKOUT, "rev-parse", "HEAD")


def test_commit_of_another_project_is_not_its_own(gcode: Gcode, server: FakeServer):
    # The same place as in gcode's own checkout
    folder = str(gcode.project / "src")
    install = ["uv", "pip", "install", "--no-deps", "--target", folder, str(CHECKOUT)]
    subprocess.run(install, check=True, capture_output=True)
    commit = commit_project(gcode)
    # Python looks here first
    gcode.env["PYTHONPATH"] = folder
    gcode.env["PYTHONDONTWRITEBYTECODE"] = "1"

    run_start = run_start_after(gcode, server)

    assert run_start["git"] == {"commit": commit, "branch": "main", "dirty": False}
    assert run_start["gcode"] == {"version": "0.1.0", "commit": None}


def test_each_line_names_the_line_before(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    before = datetime.now().astimezone()

    gcode.run("Say hi")

    session, *lines = read_session(gcode)
    assert "parent_id" not in session
    parents = [line["parent_id"] for line in lines]
    assert parents == [None, *[line["id"] for line in lines[:-1]]]
    times = [datetime.fromisoformat(line["timestamp"]) for line in [session, *lines]]
    assert times == sorted(times)
    # Comparing with a time that has no time zone would fail. The file has milliseconds.
    assert before - timedelta(milliseconds=1) <= times[0]
    assert times[-1] <= datetime.now().astimezone()


def test_file_is_there_while_the_model_answers(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    go_on = threading.Event()
    server.say("Hel", go_on, "lo")

    process = gcode.start("Say hi")
    assert server.is_waiting.wait(timeout=20)
    lines = read_session(gcode)
    go_on.set()
    process.communicate(timeout=20)

    assert [line["type"] for line in lines] == [
        "session",
        "run_start",
        "context",
        "message",
    ]
    assert lines[-1]["message"] == {"role": "user", "content": "Say hi"}


def test_reply_is_saved_before_its_tools_run(gcode: Gcode, server: FakeServer):
    # The tool itself looks at the file
    command = 'tail -n 1 "$GCODE_HOME"/sessions/*/*.jsonl'

    (tool_result,) = use_tool(gcode, server, "bash", {"command": command})

    last_line = json.loads(tool_result["content"])
    assert last_line["message"]["role"] == "assistant"
    assert last_line["message"]["content"][0]["arguments"] == {"command": command}


def saved_tool_results(gcode: Gcode) -> list[dict[str, Any]]:
    """Return the Tool Results in the only Session."""
    messages = [
        line["message"] for line in read_session(gcode) if line["type"] == "message"
    ]
    return [message for message in messages if message["role"] == "toolResult"]


def test_says_how_long_each_tool_took(gcode: Gcode, server: FakeServer):
    before = datetime.now().astimezone()

    use_tool(
        gcode,
        server,
        "bash",
        {"command": "sleep 0.2"},
        # A tool that fails took its time too
        {"command": "sleep 0.1; exit 1"},
    )

    worked, failed = saved_tool_results(gcode)
    assert worked["tool_name"] == failed["tool_name"] == "bash"
    assert [worked["is_error"], failed["is_error"]] == [False, True]
    assert worked["duration_ms"] >= 200
    assert failed["duration_ms"] >= 100
    # The file has milliseconds
    first_start = datetime.fromisoformat(worked["started_at"])
    second_start = datetime.fromisoformat(failed["started_at"])
    assert before - timedelta(milliseconds=1) <= first_start
    assert first_start + timedelta(milliseconds=199) <= second_start


def test_says_how_long_a_stopped_tool_took(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    command = "sleep 0.2; echo yes > running; sleep 60"
    server.call_tools(("bash", {"command": command}), ("bash", {"command": command}))

    process = gcode.start("Go")
    wait_for_text(gcode.project / "running")
    process.send_signal(signal.SIGINT)
    process.communicate(timeout=20)

    stopped, never_started = saved_tool_results(gcode)
    assert stopped["tool_name"] == never_started["tool_name"] == "bash"
    assert stopped["started_at"]
    assert stopped["duration_ms"] >= 200
    assert never_started["started_at"] is None
    assert never_started["duration_ms"] is None


def test_says_that_the_answer_got_too_long(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Once upon a", stop_reason="max_tokens")

    gcode.run("Tell me a story")

    run_end = read_session(gcode)[-1]
    assert run_end["type"] == "run_end"
    assert run_end["stop_reason"] == "length"
    assert run_end["error"] is None


def test_says_why_the_model_failed(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(401, "this key is not valid")

    gcode.run("Say hi")

    reply, run_end = read_session(gcode)[-2:]
    assert reply["message"]["stop_reason"] == "error"
    assert run_end["type"] == "run_end"
    assert run_end["stop_reason"] == "error"
    assert "this key is not valid" in run_end["error"]


def test_says_that_the_user_stopped_it(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    never_sent = threading.Event()
    server.say("Hel", never_sent, "lo")

    process = gcode.start("Say hi")
    assert server.is_waiting.wait(timeout=20)
    process.send_signal(signal.SIGINT)
    process.communicate(timeout=20)
    never_sent.set()

    reply, run_end = read_session(gcode)[-2:]
    assert reply["message"]["stop_reason"] == "aborted"
    assert run_end["type"] == "run_end"
    assert run_end["stop_reason"] == "aborted"
    assert run_end["error"] is None


# The gcode command, with a bug in the AI layer
BROKEN_GCODE = """
import sys
from gcode.coding_agent import agent_session, cli

async def broken_stream(model, context):
    raise KeyError("oops")
    yield

agent_session.stream = broken_stream
sys.exit(cli.main())
"""


def test_says_where_gcode_crashed(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    result = subprocess.run(
        [sys.executable, "-c", BROKEN_GCODE, "Say hi"],
        cwd=gcode.cwd,
        env=gcode.env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    # A bug still looks like one
    assert result.returncode == 1
    assert "Traceback" in result.stderr
    *_, reply, run_end = read_session(gcode)
    assert reply["message"]["stop_reason"] == "crashed"
    assert run_end["type"] == "run_end"
    assert run_end["stop_reason"] == "crashed"
    assert run_end["error"].endswith("KeyError: 'oops'")
    assert "in broken_stream" in run_end["error"]


def test_model_is_not_asked_without_a_file(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    # A file where the folder should be
    (gcode.settings / "sessions").touch()

    result = gcode.run("Say hi")

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    assert str(gcode.settings / "sessions") in result.stderr
    assert "Traceback" not in result.stderr
    assert server.requests == []


def test_run_ends_when_a_line_cannot_be_written(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    size_limit = 200_000
    server.say("a" * size_limit, tool_calls=[("bash", {"command": "touch ran"})])

    # Like a full disk, but only for the files that this gcode writes
    before = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size_limit, before[1]))
    process = gcode.start("Go")
    resource.setrlimit(resource.RLIMIT_FSIZE, before)
    stdout, stderr = process.communicate(timeout=20)

    assert process.returncode == 1
    assert stdout == ""
    assert stderr.startswith("Error: ")
    assert str(session_path(gcode)) in stderr
    assert "Traceback" not in stderr
    # The reply was not saved, so its tool did not run
    assert not (gcode.project / "ran").exists()
    # What was saved before is still good
    *lines, _broken_line = session_path(gcode).read_text(encoding="utf-8").split("\n")
    assert json.loads(lines[-1])["message"] == {"role": "user", "content": "Go"}


def test_only_the_user_can_read_it(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    # The most open setting: without a mode of its own, everybody could write the file
    before = os.umask(0)
    process = gcode.start("Say hi")
    os.umask(before)
    process.communicate(timeout=20)

    path = session_path(gcode)
    modes = [stat.S_IMODE(p.stat().st_mode) for p in (path, *path.parents[:2])]
    assert path.parents[1] == gcode.settings / "sessions"
    assert [oct(mode) for mode in modes] == ["0o600", "0o700", "0o700"]


def test_api_key_is_not_in_it(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model") | {"apiKey": "$MY_KEY"}})
    gcode.env["MY_KEY"] = "key-from-env"
    server.say("Hello")

    gcode.run("Say hi")

    text = session_path(gcode).read_text(encoding="utf-8")
    assert "key-from-env" not in text


def test_api_key_in_an_error_is_not_saved(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(401, "Incorrect API key provided: test-key")

    result = gcode.run("Say hi")

    assert "Incorrect API key provided: " in result.stderr
    assert "test-key" not in result.stderr
    assert "test-key" not in session_path(gcode).read_text(encoding="utf-8")


def test_text_stays_readable(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("好的")

    gcode.run("改一下 hello.py")

    text = session_path(gcode).read_text(encoding="utf-8")
    assert "改一下 hello.py" in text
    assert "好的" in text


def test_prompt_with_a_broken_byte_is_saved_too(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    # This is how Python passes on the byte ff, which is not valid UTF-8
    result = gcode.run("Say \udcff")

    # It cannot be sent to the model, and gcode says so
    assert result.stderr.startswith("Error: ")
    user, _reply, run_end = read_session(gcode)[-3:]
    assert user["message"]["content"] == "Say \udcff"
    assert run_end["stop_reason"] == "error"


def test_folders_with_the_same_name_are_kept_apart(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    for parent in ("work", "practice"):
        gcode.cwd = gcode.project / parent / "shop"
        gcode.cwd.mkdir(parents=True)
        server.say("Hello")
        gcode.run("Say hi")

    names = [path.name for path in (gcode.settings / "sessions").iterdir()]
    assert len(names) == 2
    for name in names:
        assert re.fullmatch(r"shop-[0-9a-f]{6}", name)


def test_file_name_has_the_time_and_the_id(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")

    gcode.run("Say hi")

    session = read_session(gcode)[0]
    start = datetime.fromisoformat(session["timestamp"])
    name = f"{start:%Y-%m-%dT%H-%M-%S}_{session['id']}.jsonl"
    assert session_path(gcode).name == name


def test_no_run_leaves_no_file(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    assert gcode.run("models").returncode == 0
    assert gcode.run("--help").returncode == 0

    assert [path.name for path in gcode.settings.iterdir()] == ["models.json"]
