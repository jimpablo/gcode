"""Go on with a Session: run the real gcode again, and look at what the model gets."""

import json
import os
import signal
import subprocess
import threading
from pathlib import Path
from typing import Any

from conftest import (
    GCODE,
    Gcode,
    provider,
    read_session,
    session_path,
    wait_for_text,
)
from fake_server import FakeServer

VERSION_1 = Path(__file__).parent / "sessions" / "version-1.jsonl"


def asked(server: FakeServer) -> list[str]:
    """Return what the user has said, as the model got it in the last request."""
    messages = server.requests[-1].body["messages"]
    return [message["content"] for message in messages if message["role"] == "user"]


def write_session(path: Path, lines: list[dict[str, Any]]) -> None:
    """Replace a Session with these lines."""
    text = "".join(json.dumps(line) + "\n" for line in lines)
    path.write_text(text, encoding="utf-8")


def assert_refused(result: subprocess.CompletedProcess[str], reason: str) -> None:
    """Check for a short error. The fake server checks that the model is not asked."""
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("Error: ")
    assert reason in result.stderr
    assert result.stderr.count("\n") == 1


def test_model_knows_the_conversation_so_far(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    (gcode.project / "hello.py").write_text('print("Hi")\n', encoding="utf-8")
    server.say(
        "Let me look.",
        thinking="Which file?",
        signature="signed",
        tool_calls=[("read", {"path": "hello.py"})],
    )
    server.say("It prints Hi.")
    gcode.run("What does hello.py do?")
    first_run = read_session(gcode)

    server.say("Yes.")
    result = gcode.run("--continue", "Are you sure?")
    server.say("Bye.")
    gcode.run("-c", "Thanks")

    assert result.returncode == 0
    assert result.stdout == "Yes.\n"
    assert result.stderr == ""
    # The first Run sent all but its last reply
    before = server.requests[1].body["messages"]
    assert len(before) == 3
    assert server.requests[3].body["messages"] == [
        *before,
        {"role": "assistant", "content": [{"type": "text", "text": "It prints Hi."}]},
        {"role": "user", "content": "Are you sure?"},
        {"role": "assistant", "content": [{"type": "text", "text": "Yes."}]},
        {"role": "user", "content": "Thanks"},
    ]
    # The new lines are at the end of the same file, and what was there is unchanged
    lines = read_session(gcode)
    assert lines[: len(first_run)] == first_run
    assert [line["type"] for line in lines[len(first_run) :]] == [
        "run_start",
        "message",
        "message",
        "run_end",
    ] * 2
    parents = [line["parent_id"] for line in lines[1:]]
    assert parents == [None, *[line["id"] for line in lines[1:-1]]]


def test_long_output_can_still_be_read(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("bash", {"command": "seq 2501"}))
    server.say("Done")
    gcode.run("Count")
    folder = session_path(gcode).with_suffix("")
    (output_file,) = folder.iterdir()

    server.call_tools(
        ("read", {"path": str(output_file), "limit": 2}),
        ("bash", {"command": "seq 2501"}),
    )
    server.say("Done")
    gcode.run("--continue", "How does it begin?")

    # The model knows the path from the first Run
    messages = server.requests[2].body["messages"]
    assert f"Full output: {output_file}]" in messages[2]["content"][0]["content"]
    read_result = server.requests[3].body["messages"][-1]["content"][0]
    assert read_result["content"].startswith("1\n2\n")
    # The second Run keeps its output in the same place
    assert len(list(folder.iterdir())) == 2


def test_takes_the_session_that_was_written_to_last(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    # The outer gcode starts first and ends last
    server.call_tools(("bash", {"command": f"{GCODE} Inner"}))
    server.say("Done")
    server.say("Done")
    gcode.run("Outer")

    server.say("Hello")
    gcode.run("--continue", "Go on")

    prompts = [prompt for prompt in asked(server) if isinstance(prompt, str)]
    assert prompts == ["Outer", "Go on"]


def test_session_of_another_folder_is_never_used(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    # The Sessions of these two are saved in the same place
    for name in ("work/shop", "work-shop"):
        gcode.cwd = gcode.project / name
        gcode.cwd.mkdir(parents=True)
        assert_refused(gcode.run("--continue", "Go on"), str(gcode.cwd))
        server.say("Hello")
        gcode.run(f"This is {name}")
    assert len(list(gcode.settings.glob("sessions/*"))) == 1

    # Its Session is not the last one there
    gcode.cwd = gcode.project / "work/shop"
    server.say("Hello")
    gcode.run("--continue", "Go on")

    assert asked(server) == ["This is work/shop", "Go on"]


def test_session_without_a_message_is_not_used(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    gcode.run("Say hi")
    path = session_path(gcode)
    lines = path.read_bytes().splitlines(keepends=True)
    header, run_start, context, message = lines[:4]
    # What can be left when gcode is killed, or the disk is full, right at the start
    leftovers = [
        b"",
        header[:50],
        header,
        header + run_start[:50],
        header + run_start,
        header + run_start + context[:50],
        header + run_start + context,
        header + run_start + context + message[:50],
    ]
    for number, data in enumerate(leftovers):
        path.with_name(f"leftover-{number}.jsonl").write_bytes(data)

    server.say("Hello")
    gcode.run("--continue", "Go on")

    assert asked(server) == ["Say hi", "Go on"]


def test_context_is_written_only_when_it_changed(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    rules = gcode.project / "AGENTS.md"
    rules.write_text("Old rule", encoding="utf-8")
    server.say("Hello")
    gcode.run("Say hi")

    for text in ("New rule", "New rule", "Old rule"):
        rules.write_text(text, encoding="utf-8")
        server.say("Hello")
        gcode.run("--continue", "Go on")
        assert text in server.requests[-1].body["system"]

    prompts = [
        line["system_prompt"]
        for line in read_session(gcode)
        if line["type"] == "context"
    ]
    # Going back to the old rule is a change too
    assert prompts == [server.requests[number].body["system"] for number in (0, 1, 3)]


def test_keeps_the_last_model(gcode: Gcode, server: FakeServer):
    gcode.write_models(
        {"first": provider(server, "small"), "fake": provider(server, "a", "team/b")}
    )
    server.say("Hello")
    gcode.run("--model", "fake/a", "Say hi")
    server.say("Hello")
    gcode.run("--continue", "--model", "fake/team/b", "Go on")
    # The key is not in the Session. It comes from models.json again.
    changed = provider(server, "a", "team/b") | {"apiKey": "new-key"}
    gcode.write_models({"first": provider(server, "small"), "fake": changed})
    server.say("Hello")
    gcode.run("--continue", "Go on")

    used = [
        (request.body["model"], request.authorization) for request in server.requests
    ]
    assert used == [
        ("a", "Bearer test-key"),
        ("team/b", "Bearer test-key"),
        ("team/b", "Bearer new-key"),
    ]


def test_thinking_of_another_model_is_not_sent(gcode: Gcode, server: FakeServer):
    # The same model id at two Providers is not the same Model
    gcode.write_models(
        {"one": provider(server, "model"), "two": provider(server, "model")}
    )
    thoughts: dict[str, Any] = {
        "thinking": "Hm",
        "signature": "signed",
        "hidden_thinking": "secret",
    }
    server.say("From one", **thoughts)
    gcode.run("--model", "one/model", "Say hi")
    server.say("From two", **thoughts)
    gcode.run("--continue", "--model", "two/model", "Go on")
    server.say("Bye")
    gcode.run("--continue", "Go on")

    thinking = [
        {"type": "thinking", "thinking": "Hm", "signature": "signed"},
        {"type": "redacted_thinking", "data": "secret"},
    ]
    replies = [
        message["content"]
        for message in server.requests[-1].body["messages"]
        if message["role"] == "assistant"
    ]
    assert replies == [
        [{"type": "text", "text": "From one"}],
        [*thinking, {"type": "text", "text": "From two"}],
    ]


def test_goes_on_from_the_last_line(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    gcode.run("Say hi")
    first_run = read_session(gcode)
    server.say("Oh")
    gcode.run("--continue", "This is a mistake")
    # A later gcode went back to the end of the first Run, and says so in its own way
    lines = read_session(gcode)
    going_back = {"type": "back", "id": "back-1", "parent_id": first_run[-1]["id"]}
    lines.append(going_back)
    # It can also tell more about a line, or about a message
    for line in lines:
        line["color"] = "blue"
        line.get("message", {})["color"] = "blue"
    write_session(session_path(gcode), lines)

    server.say("Hello again")
    result = gcode.run("--continue", "Go on")

    assert result.stdout == "Hello again\n"
    assert asked(server) == ["Say hi", "Go on"]
    new_lines = read_session(gcode)[len(lines) :]
    assert new_lines[0]["type"] == "run_start"
    assert new_lines[0]["parent_id"] == "back-1"


def test_refuses_a_session_that_it_cannot_go_on_with(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    gcode.run("Say hi")
    path = session_path(gcode)
    lines = read_session(gcode)

    def refuse(reason: str) -> None:
        before = path.read_bytes(), path.stat().st_mtime_ns
        assert_refused(gcode.run("--continue", "Go on"), reason)
        # Reading alone does not change the file
        assert (path.read_bytes(), path.stat().st_mtime_ns) == before

    write_session(path, [lines[0] | {"version": 2}, *lines[1:]])
    refuse("newer gcode")

    # Without the message, for example after a change by hand
    broken = {name: value for name, value in lines[3].items() if name != "message"}
    write_session(path, [*lines[:3], broken, *lines[4:]])
    refuse(f"line 4 of {path}")

    write_session(path, lines)
    gcode.write_models({"fake": provider(server, "other")})
    refuse("fake/model")


def test_goes_on_after_the_model_failed(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.fail(401, "this key is not valid")
    assert gcode.run("Say hi").returncode == 1

    server.say("Hello")
    result = gcode.run("--continue", "Try again")

    assert result.stdout == "Hello\n"
    assert asked(server) == ["Say hi", "Try again"]


def test_goes_on_after_ctrl_c(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    command = "echo yes > running; sleep 60"
    server.call_tools(("bash", {"command": command}))
    process = gcode.start("Wait a minute")
    wait_for_text(gcode.project / "running")
    process.send_signal(signal.SIGINT)
    process.communicate(timeout=20)
    assert process.returncode == 130

    server.say("Hello")
    result = gcode.run("--continue", "Go on")

    assert result.stdout == "Hello\n"
    prompt, reply, tool_result, next_prompt = server.requests[-1].body["messages"]
    assert prompt["content"] == "Wait a minute"
    assert reply["content"][0]["input"] == {"command": command}
    assert tool_result["content"][0]["content"] == "Operation aborted"
    assert next_prompt["content"] == "Go on"


def test_goes_on_after_a_kill_while_the_model_answers(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    never_sent = threading.Event()
    server.call_tools(("bash", {"command": "echo one"}))
    server.say(
        "Let me",
        tool_calls=[("bash", {"command": "touch two"})],
        waits_before_end=never_sent,
    )
    process = gcode.start("Do two things")
    assert server.is_waiting.wait(timeout=20)
    process.kill()
    process.communicate(timeout=20)
    never_sent.set()

    server.say("Hello")
    result = gcode.run("--continue", "Go on")

    assert result.stdout == "Hello\n"
    assert not (gcode.project / "two").exists()
    # Only the reply that was on its way is lost
    assert server.requests[2].body["messages"] == [
        *server.requests[1].body["messages"],
        {"role": "user", "content": "Go on"},
    ]


def test_goes_on_after_a_kill_while_a_command_runs(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    started = gcode.project / "started"
    server.call_tools(
        ("bash", {"command": "echo one"}),
        # A kill leaves the command alone. With `exec` it has only this one process.
        ("bash", {"command": "echo $$ >> started; exec sleep 60"}),
        ("write", {"path": "three.txt", "content": "Hi"}),
    )
    process = gcode.start("Do three things")
    wait_for_text(started)
    process.kill()
    process.communicate(timeout=20)
    os.kill(int(started.read_text(encoding="utf-8")), signal.SIGKILL)

    server.say("Hello")
    result = gcode.run("--continue", "Go on")
    server.say("Bye")
    gcode.run("--continue", "Thanks")

    assert result.stdout == "Hello\n"
    # Neither of the two ran again
    assert len(started.read_text(encoding="utf-8").splitlines()) == 1
    assert not (gcode.project / "three.txt").exists()
    interrupted = (
        "gcode was stopped before this tool finished. It may have partly run. "
        "Check what it has done before you run it again."
    )
    for request in server.requests[1:]:
        _, reply, tool_results, next_prompt = request.body["messages"][:4]
        assert len(reply["content"]) == 3
        assert [
            (part["tool_use_id"], part["content"], part["is_error"])
            for part in tool_results["content"]
        ] == [
            ("call_1", "one", False),
            ("call_2", interrupted, True),
            ("call_3", interrupted, True),
        ]
        assert next_prompt["content"] == "Go on"
    # The file only holds what really happened
    messages = [line["message"] for line in read_session(gcode) if "message" in line]
    assert [message["role"] for message in messages] == [
        "user",
        "assistant",
        "toolResult",
        *["user", "assistant"] * 2,
    ]


def test_skips_a_line_that_was_cut_off(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello")
    gcode.run("Say hi")
    server.say("你好")
    gcode.run("--continue", "In Chinese")
    path = session_path(gcode)
    # In the middle of the last reply, and even in the middle of a character
    saved = path.read_bytes()
    cut_off = saved[: saved.index("好".encode()) + 1]
    path.write_bytes(cut_off)

    server.say("Hello again")
    result = gcode.run("--continue", "Go on")
    server.say("Bye")
    gcode.run("--continue", "Thanks")

    assert result.stdout == "Hello again\n"
    assert asked(server) == ["Say hi", "In Chinese", "Go on", "Thanks"]
    # Reading changed nothing, and the next line does not stick to the broken one
    after = path.read_bytes()
    assert after.startswith(cut_off + b"\n")
    new_lines = after.removeprefix(cut_off + b"\n").splitlines()
    assert [json.loads(line)["type"] for line in new_lines] == [
        "run_start",
        "message",
        "message",
        "run_end",
    ] * 2


def test_goes_on_with_a_file_of_version_1(gcode: Gcode, server: FakeServer):
    """The file must never be changed: see the README beside it."""
    gcode.write_models({"fake": provider(server, "team/model")})
    # This only makes the place for the file
    server.say("Hello")
    gcode.run("Say hi")
    header, rest = VERSION_1.read_text(encoding="utf-8").split("\n", 1)
    header = header.replace("/home/ada/shop", str(gcode.project))
    session_path(gcode).write_text(f"{header}\n{rest}", encoding="utf-8")

    server.say("Done")
    result = gcode.run("--continue", "Try again")

    assert result.stdout == "Done\n"
    assert server.requests[-1].body["model"] == "team/model"
    assert server.requests[-1].body["messages"] == [
        {"role": "user", "content": "What does hello.py do?"},
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "Which file?", "signature": "signed"},
                {"type": "redacted_thinking", "data": "secret"},
                {"type": "text", "text": "Let me look."},
                {
                    "type": "tool_use",
                    "id": "call_1",
                    "name": "read",
                    "input": {"path": "hello.py"},
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": 'print("Hi")\n',
                    "is_error": False,
                }
            ],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "它打印 Hi。"}]},
        # The model failed here, and the empty reply is left out
        {"role": "user", "content": "Change Hi to Hello"},
        {"role": "user", "content": "Try again"},
    ]
