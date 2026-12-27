"""Let the real gcode command run commands. The fake server plays the model."""

import asyncio
import os
import re
import signal
import time
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

import pytest
from conftest import Gcode, provider, session_path, use_tool, wait_for_text
from fake_server import FakeServer
from faux import Faux

from gcode.agent.agent import Agent
from gcode.coding_agent.tools.bash import create_bash_tool


def bash(
    gcode: Gcode, server: FakeServer, *calls: dict[str, Any]
) -> list[dict[str, Any]]:
    return use_tool(gcode, server, "bash", *calls)


def test_runs_a_command_in_the_project_folder(gcode: Gcode, server: FakeServer):
    (gcode.project / "hello.py").touch()

    (tool_result,) = bash(gcode, server, {"command": "ls; echo oops >&2; echo done"})

    assert tool_result["is_error"] is False
    assert tool_result["content"] == "hello.py\noops\ndone"


def test_failed_command_still_shows_its_output(gcode: Gcode, server: FakeServer):
    with_output, silent = bash(
        gcode, server, {"command": "echo 1 failed; exit 3"}, {"command": "false"}
    )

    assert with_output["is_error"] is True
    assert with_output["content"] == "1 failed\n\nCommand exited with code 3"
    assert silent["is_error"] is True
    assert silent["content"] == "(no output)\n\nCommand exited with code 1"


def test_says_when_a_command_prints_nothing(gcode: Gcode, server: FakeServer):
    (tool_result,) = bash(gcode, server, {"command": "true"})

    assert tool_result["is_error"] is False
    assert tool_result["content"] == "(no output)"


# Starts a program in the background, writes down both process ids, and waits
SLOW_COMMAND = "echo started; sleep 60 & echo $$ $! > pids; wait"


def assert_all_stopped(pids_file: Path) -> None:
    """Check that the processes of SLOW_COMMAND are gone, or go away very soon."""
    pids = [int(pid) for pid in pids_file.read_text(encoding="utf-8").split()]
    assert len(pids) == 2
    deadline = time.monotonic() + 5
    for pid in pids:
        while is_running(pid):
            assert time.monotonic() < deadline, f"Process {pid} is still running"
            time.sleep(0.01)


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_timeout_stops_everything_the_command_started(gcode: Gcode, server: FakeServer):
    (tool_result,) = bash(gcode, server, {"command": SLOW_COMMAND, "timeout": 2})

    assert tool_result["is_error"] is True
    assert tool_result["content"] == "started\n\nCommand timed out after 2 seconds"
    assert_all_stopped(gcode.project / "pids")


@pytest.mark.parametrize(
    ("number", "exit_code"),
    [(signal.SIGINT, 130), (signal.SIGTERM, 143), (signal.SIGHUP, 129)],
)
def test_signal_stops_everything_the_command_started(
    gcode: Gcode, server: FakeServer, number: signal.Signals, exit_code: int
):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("bash", {"command": SLOW_COMMAND}))
    pids_file = gcode.project / "pids"

    process = gcode.start("Go")
    wait_for_text(pids_file)
    process.send_signal(number)
    stdout, stderr = process.communicate(timeout=20)

    assert process.returncode == exit_code
    assert stdout == ""
    assert stderr == ""
    assert_all_stopped(pids_file)


def test_closed_window_does_not_stop_gcode_after_nohup(
    gcode: Gcode, server: FakeServer
):
    gcode.write_models({"fake": provider(server, "model")})
    # gcode is the parent of the command, so this is the signal of a closed window
    command = "kill -HUP $PPID; sleep 0.1; echo still here"
    server.call_tools(("bash", {"command": command}))
    server.say("Done")

    # nohup does the same: the programs it starts ignore the signal
    before = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    process = gcode.start("Go")
    signal.signal(signal.SIGHUP, before)
    stdout, _ = process.communicate(timeout=20)

    assert process.returncode == 0
    assert stdout == "Done\n"


@pytest.mark.parametrize("timeout", [0, -1])
def test_impossible_timeout_does_not_run_the_command(
    gcode: Gcode, server: FakeServer, timeout: int
):
    (tool_result,) = bash(gcode, server, {"command": "touch ran", "timeout": timeout})

    assert tool_result["is_error"] is True
    assert "timeout" in tool_result["content"]
    assert not (gcode.project / "ran").exists()


def test_cancelled_tool_stops_everything_the_command_started(
    faux: Faux, tmp_path: Path
):
    pids_file = tmp_path / "pids"
    bash_tool = create_bash_tool(tmp_path, TemporaryFile)
    agent = Agent(faux.stream, "", [bash_tool])
    faux.call_tools(("bash", {"command": SLOW_COMMAND}))

    async def leave_halfway() -> None:
        run = asyncio.create_task(agent.prompt("Go", faux.model))
        await asyncio.to_thread(wait_for_text, pids_file)
        assert not run.done()

    # At its end, asyncio.run cancels the tasks that are still running, and waits
    start = time.monotonic()
    asyncio.run(leave_halfway())

    assert time.monotonic() - start < 30, "The command went on until its own end"
    assert_all_stopped(pids_file)


def test_does_not_wait_for_a_program_in_the_background(
    gcode: Gcode, server: FakeServer
):
    command = "sleep 10 & echo $! > pid; echo started"

    (tool_result,) = bash(gcode, server, {"command": command})

    pid = int((gcode.project / "pid").read_text(encoding="utf-8"))
    assert is_running(pid)
    os.kill(pid, signal.SIGKILL)
    assert tool_result["is_error"] is False
    assert tool_result["content"] == "started"


LONG_OUTPUT_NOTE = re.compile(r"\n\n\[Showing (.+)\. Full output: (.+)\]")


def split_long_output(content: str) -> tuple[str, str, Path]:
    """Return what the model sees, what the note says, and where the full output is."""
    note = LONG_OUTPUT_NOTE.search(content)
    assert note is not None
    return content[: note.start()], note[1], Path(note[2])


def test_keeps_long_output_beside_the_session(gcode: Gcode, server: FakeServer):
    _fits, first, second = bash(
        gcode,
        server,
        {"command": "seq 2000"},
        {"command": "echo first; seq 2500"},
        {"command": "echo second; seq 2500; exit 1"},
    )

    paths = [split_long_output(result["content"])[2] for result in (first, second)]
    # Only these two: the model has seen all of the short one
    folder = session_path(gcode).with_suffix("")
    assert sorted(folder.iterdir()) == sorted(paths)
    numbers = b"".join(b"%d\n" % number for number in range(1, 2501))
    assert paths[0].read_bytes() == b"first\n" + numbers
    assert paths[1].read_bytes() == b"second\n" + numbers


def test_short_output_leaves_no_folder(gcode: Gcode, server: FakeServer):
    bash(gcode, server, {"command": "seq 2000"})

    path = session_path(gcode)
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("name", ["INT", "KILL"])
def test_stopped_command_leaves_no_file(gcode: Gcode, server: FakeServer, name: str):
    temp_folder = gcode.home / "temp"
    temp_folder.mkdir()
    gcode.env["TMPDIR"] = str(temp_folder)
    gcode.write_models({"fake": provider(server, "model")})
    # The command stops gcode, its parent. A pipe cannot hold this many numbers, so by
    # then gcode has read most of them.
    server.call_tools(("bash", {"command": f"seq 100000; kill -{name} $PPID; sleep 5"}))

    result = gcode.run("Go")

    assert result.returncode == {"INT": 130, "KILL": -signal.SIGKILL}[name]
    # Nobody would know what it is, and it can be huge
    path = session_path(gcode)
    assert list(path.parent.iterdir()) == [path]
    assert list(temp_folder.iterdir()) == []


def test_shows_the_last_2000_lines(gcode: Gcode, server: FakeServer):
    fits, too_long, too_long_and_failed = bash(
        gcode,
        server,
        {"command": "seq 2000"},
        {"command": "seq 2501"},
        {"command": "seq 2501; exit 1"},
    )

    assert fits["content"].startswith("1\n2\n")
    assert fits["content"].endswith("\n1999\n2000")
    shown, note, _ = split_long_output(too_long["content"])
    assert shown.startswith("502\n503\n")
    assert shown.endswith("\n2500\n2501")
    assert note == "lines 502-2501 of 2501"
    assert too_long_and_failed["is_error"] is True
    assert too_long_and_failed["content"].startswith("502\n503\n")
    assert too_long_and_failed["content"].endswith("]\n\nCommand exited with code 1")


def test_shows_the_last_50_kb(gcode: Gcode, server: FakeServer):
    # 342 characters, but 1024 bytes: each 你 takes 3
    line = "你" * 341 + "\n"
    (gcode.project / "wide.txt").write_text(line * 60, encoding="utf-8")

    (tool_result,) = bash(gcode, server, {"command": "cat wide.txt"})

    shown, note, output_file = split_long_output(tool_result["content"])
    assert shown + "\n" == line * 50
    assert note == "lines 11-60 of 60"
    assert output_file.read_text(encoding="utf-8") == line * 60


@pytest.mark.parametrize("line_end", ["", "\n", "\n\n"])
def test_line_that_is_too_long_shows_its_end(
    gcode: Gcode, server: FakeServer, line_end: str
):
    text = "first\n" + "x" * 60_000 + "the end" + line_end
    (gcode.project / "long.txt").write_text(text, encoding="utf-8")

    (tool_result,) = bash(gcode, server, {"command": "cat long.txt"})

    shown, note, output_file = split_long_output(tool_result["content"])
    assert shown.startswith("xxx")
    assert shown.rstrip().endswith("xxxthe end")
    assert len(shown) == 51_200
    assert note == "the last 50KB"
    assert output_file.read_text(encoding="utf-8") == text


def test_line_of_exactly_50_kb_is_not_too_long(gcode: Gcode, server: FakeServer):
    (gcode.project / "fits.txt").write_text("x" * 51_200 + "\n", encoding="utf-8")

    (tool_result,) = bash(gcode, server, {"command": "cat fits.txt"})

    assert tool_result["content"] == "x" * 51_200


def test_empty_lines_count_too(gcode: Gcode, server: FakeServer):
    after_text, only_empty = bash(
        gcode,
        server,
        {"command": "echo oops; yes '' | head -2500"},
        {"command": "yes '' | head -60000"},
    )

    shown, note, _ = split_long_output(after_text["content"])
    assert shown == "\n" * 1999
    assert note == "lines 502-2501 of 2501"
    shown, note, _ = split_long_output(only_empty["content"])
    assert shown == "\n" * 1999
    assert note == "lines 58001-60000 of 60000"


def test_shows_output_that_is_not_utf_8(gcode: Gcode, server: FakeServer):
    (tool_result,) = bash(gcode, server, {"command": r"printf 'caf\xe9 ok'"})

    assert tool_result["is_error"] is False
    assert tool_result["content"] == "caf\ufffd ok"
