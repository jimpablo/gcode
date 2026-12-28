"""See in the TUI what every tool did. The fake server plays the model."""

import re
import threading

import pytest
from conftest import Gcode, OpenTui, read_session
from fake_server import FakeServer
from pydantic import BaseModel

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent import agent_session
from gcode.coding_agent.types import ToolDefinition


async def test_command_shows_the_end_of_its_output(
    open_tui: OpenTui, server: FakeServer
):
    server.say("I'll count.", tool_calls=[("bash", {"command": "seq 1 17"})])
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        *box, time, last = tui.talk[2:]
        assert box == [
            "$ seq 1 17",
            "... 12 more lines, Ctrl+O",
            "13",
            "14",
            "15",
            "16",
            "17",
        ]
        assert re.fullmatch(r"Took \d\.\ds", time)
        assert last == "Done."
        assert tui.color_behind("$ seq 1 17") == "green"


async def test_failed_command_shows_the_end_of_its_error(
    open_tui: OpenTui, server: FakeServer
):
    server.call_tools(("bash", {"command": "seq 1 9; echo FAILED test_add; exit 3"}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        assert tui.talk[1:-2] == [
            "$ seq 1 9; echo FAILED test_add; exit 3",
            "... 7 more lines, Ctrl+O",
            "8",
            "9",
            "FAILED test_add",
            "Command exited with code 3",
        ]
        assert tui.color_behind("FAILED test_add") == "red"


async def test_long_line_takes_no_more_room_than_five_short_ones(
    open_tui: OpenTui, server: FakeServer
):
    # The screen has room for a bit less than 100 characters
    command = "echo first; for i in $(seq 1 200); do printf 'word%03d ' $i; done"
    server.call_tools(("bash", {"command": command}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        box = tui.talk[2:-2]
        assert box[0] == "... 2 more lines, Ctrl+O"
        assert len(box) == 6
        # The end is there, and nothing in between is missing
        words = " ".join(box[1:]).split()
        assert words[-1] == "word200"
        assert words == [f"word{n:03}" for n in range(201 - len(words), 201)]


async def test_note_about_the_full_output_takes_no_room(
    open_tui: OpenTui, server: FakeServer
):
    """The tool tells the model where all of the output is. That can take many rows."""
    command = "seq 1 5000; echo FAILED test_add; exit 1"
    server.call_tools(("bash", {"command": command}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        # The model got 2000 lines, a note and the exit code, with an empty line before
        # each of the two. The last 5 without the note are shown.
        assert tui.talk[1:-2] == [
            f"$ {command}",
            "... 1999 more lines, Ctrl+O",
            "4999",
            "5000",
            "FAILED test_add",
            "Command exited with code 1",
        ]
        await tui.press("ctrl+o")
        await tui.wait_for("[Showing lines 3002-5001 of 5001. Full output:")


async def test_file_that_was_read_shows_only_its_path(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    (gcode.project / "calc.py").write_text("SECRET = 1\n", encoding="utf-8")
    server.call_tools(("read", {"path": "calc.py"}), ("read", {"path": "gone.py"}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        _, good, bad, *error, _ = tui.talk
        assert good == "read calc.py"
        assert tui.color_behind(good) == "green"
        assert bad == "read gone.py"
        assert "No such file" in " ".join(error)
        assert tui.color_behind(bad) == "red"


async def test_edit_shows_the_lines_that_were_removed_and_added(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    code = "def add(a, b):\r\n    return a - b\r\n\r\nx = 1\r\ny = 2\r\n"
    (gcode.project / "calc.py").write_bytes(code.encode())
    edits = [
        {
            "oldText": "def add(a, b):\r\n    return a - b\r\n",
            "newText": "def add(a, b):\n    # Not minus\n    return a + b\n",
        },
        {"oldText": "x = 1\n", "newText": ""},
    ]
    server.call_tools(("edit", {"path": "calc.py", "edits": edits}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        assert tui.talk[1:-1] == [
            "edit calc.py",
            "-     return a - b",
            "+     # Not minus",
            "+     return a + b",
            "- x = 1",
        ]
        assert tui.color_behind("edit calc.py") == "green"


async def test_failed_edit_shows_its_error_and_no_change(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    (gcode.project / "calc.py").write_text("x = 1\n", encoding="utf-8")
    edits = [{"oldText": "y = 1", "newText": "y = 2"}]
    server.call_tools(("edit", {"path": "calc.py", "edits": edits}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        assert tui.talk[1] == "edit calc.py"
        assert tui.talk[2].startswith("edits[0]: oldText was not found.")
        assert "y = 2" not in tui.screen
        assert tui.color_behind("edit calc.py") == "red"


async def test_write_shows_the_start_of_the_file(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    content = "".join(f"line {number}\n" for number in range(1, 13))
    server.call_tools(("write", {"path": "new.txt", "content": content}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        assert tui.talk[1:-1] == [
            "write new.txt",
            *[f"line {number}" for number in range(1, 11)],
            "... 2 more lines, Ctrl+O",
        ]


async def test_ctrl_o_opens_and_closes_all_boxes(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    (gcode.project / "notes.txt").write_text("buy milk\n", encoding="utf-8")
    server.call_tools(
        ("bash", {"command": "seq -f 'part %g' 1 7"}), ("read", {"path": "notes.txt"})
    )
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        closed = tui.talk
        assert "part 1" not in closed
        assert "buy milk" not in closed

        await tui.press("ctrl+o")
        await tui.wait_for("buy milk")
        assert tui.talk[2:9] == [f"part {number}" for number in range(1, 8)]
        assert "Ctrl+O" not in tui.screen

        await tui.press("ctrl+o")
        await tui.wait_until(lambda: tui.talk == closed, "The boxes are not closed")


async def test_ctrl_o_works_during_a_run(open_tui: OpenTui, server: FakeServer):
    end = threading.Event()
    server.call_tools(("bash", {"command": "seq -f 'first %g' 1 7"}))
    server.call_tools(
        ("bash", {"command": "seq -f 'second %g' 1 7"}), waits_before_start=end
    )
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("first 7")
        assert "first 1" not in tui.screen
        await tui.press("ctrl+o")
        await tui.wait_for("first 1")
        end.set()
        # The next box is open from the start
        await tui.wait_for("second 1")
        await tui.wait_for("Done.")


async def test_running_command_has_a_timer(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    command = "until [ -e go ]; do sleep 0.01; done; echo over"
    server.call_tools(("bash", {"command": command}), ("bash", {"command": "echo 2"}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Running for 0s")
        # The second command has not begun
        assert tui.talk[1:] == [f"$ {command}", "Running for 0s", "$ echo 2"]
        assert tui.color_behind("$ until") == "gray"
        await tui.wait_for("Running for 1s")
        await tui.wait_for("Running bash... 1s, Esc to stop")

        (gcode.project / "go").touch()
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        assert "Running" not in tui.screen
        times = [line for line in tui.talk if line.startswith("Took ")]
        first, second = [float(time[5:-1]) for time in times]
        assert first >= 1
        assert second < 1
        assert tui.color_behind("$ until") == "green"


# Red, clear the screen, and a window title
CODES = "\x1b[1;31m\x1b[2J\x1b]0;title\x07"


async def test_strange_text_does_not_break_the_screen(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    """In the output, in the arguments, in an error, and in the name of a tool."""
    printed = f"[/bold] a{CODES}b [red]\r\n\r\n\x1b[0m\n"
    (gcode.project / "strange").write_bytes(printed.encode())
    server.call_tools(
        ("bash", {"command": "cat strange #[/x]"}),
        ("bash", {"command": f"cat strange; exit 1 #{CODES}"}),
        ("write", {"path": f"[/x]{CODES}.py", "content": f"[/y]{CODES} = 1\n"}),
        ("edit", {"path": "a", "edits": [{"oldText": CODES, "newText": "[/z]"}]}),
        (f"[/to]{CODES}ol", {}),
    )
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        for _ in ("closed", "open"):
            talk = [line for line in tui.talk if not line.startswith("Took")]
            assert talk[1:7] == [
                "$ cat strange #[/x]",
                "[/bold] ab [red]",
                "$ cat strange; exit 1 #",
                "[/bold] ab [red]",
                "Command exited with code 1",
                "write [/x].py",
            ]
            assert "[/y] = 1" in talk
            assert "[/to]ol" in talk
            assert tui.is_all_text
            await tui.press("ctrl+o")

    # The model still gets the output as it was
    results = server.requests[1].body["messages"][-1]["content"]
    assert results[0]["content"] == printed.removesuffix("\n")
    lines = [line for line in read_session(gcode) if line["type"] == "message"]
    assert lines[2]["message"]["content"] == printed.removesuffix("\n")


async def test_tool_call_that_makes_no_sense_still_has_a_box(
    open_tui: OpenTui, server: FakeServer
):
    server.call_tools(
        ("bash", {}),
        ("edit", {"path": "calc.py", "edits": "all"}),
        ("write", '{"path": "a", "conte'),
        ("fly", {"to": "the moon"}),
    )
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        await tui.press("ctrl+o")
        await tui.wait_until(lambda: "Ctrl+O" not in tui.screen, "A box is closed")

        talk = " ".join(tui.talk)
        assert "bash 1 validation error for BashArguments command" in talk
        assert "edit 1 validation error for EditArguments edits" in talk
        assert "write Invalid arguments for write: " in talk
        assert "fly Tool fly not found" in talk
        for name in ("bash 1", "edit 1", "write Inv", "fly Tool"):
            assert tui.color_behind(name.split()[1]) == "red"


async def test_tool_that_says_nothing_about_its_box_shows_name_and_output(
    open_tui: OpenTui, server: FakeServer, monkeypatch: pytest.MonkeyPatch
):
    class NoArguments(BaseModel):
        pass

    async def execute(_: NoArguments, __: ToolUpdateCallback) -> str:
        return "sunny"

    weather = ToolDefinition(
        name="weather",
        description="",
        parameters=NoArguments,
        execute=execute,
        prompt_guidelines=[],
    )
    monkeypatch.setattr(agent_session, "create_read_tool", lambda cwd: weather)
    server.call_tools(("weather", {}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        assert tui.talk[1:-1] == ["weather", "sunny"]
        assert tui.color_behind("weather") == "green"


async def test_ctrl_o_keeps_the_place_of_a_reader(
    open_tui: OpenTui, server: FakeServer
):
    calls = [("bash", {"command": f"seq -f 'c{n}-%g' 1 30"}) for n in range(20)]
    server.call_tools(*calls)
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        # Whoever is at the end stays there
        await tui.press("ctrl+o")
        await tui.wait_for("c19-1")
        assert "Done." in tui.screen
        await tui.press("ctrl+o")
        await tui.wait_for("more lines")
        assert "Done." in tui.screen

        await tui.scroll_up()
        await tui.scroll_up()
        await tui.wait_until(lambda: "Done." not in tui.screen, "The end is visible")
        title = next(line for line in tui.talk if line.startswith("$ seq"))
        await tui.press("ctrl+o")
        await tui.wait_until(lambda: "more lines" not in tui.screen, "Not open")
        await tui.wait_for(title)
        await tui.press("ctrl+o")
        await tui.wait_for("more lines")
        await tui.wait_for(title)


async def test_text_in_a_box_can_be_copied(open_tui: OpenTui, server: FakeServer):
    server.call_tools(("bash", {"command": "echo 'some words'; exit 1"}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        await tui.select("exited with code")
        await tui.press("ctrl+c")
        assert tui.clipboard == "exited with code"


async def test_copied_line_has_no_breaks_that_were_not_there(
    open_tui: OpenTui, server: FakeServer
):
    command = "seq 1 9; echo $(seq -f 'word%03g' 1 20)"
    server.call_tools(("bash", {"command": command}))
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        assert "more lines" in tui.screen
        await tui.select("word010", to="word014")
        await tui.press("ctrl+c")
        assert tui.clipboard == "word010 word011 word012 word013 word014"


async def test_closing_a_long_box_does_not_lose_it(
    open_tui: OpenTui, server: FakeServer
):
    before = [("bash", {"command": f"echo {number}"}) for number in range(10)]
    long = ("bash", {"command": "seq -f 'part %g' 1 150"})
    server.call_tools(*before, long, *before)
    server.say("Done.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Done.")
        await tui.wait_for_end()
        await tui.press("ctrl+o")
        await tui.wait_until(lambda: "more lines" not in tui.screen, "Not open")
        # Until the middle of the long one fills the screen
        while "part 80" not in tui.screen:
            await tui.scroll_up()
        assert "$" not in tui.screen
        await tui.press("ctrl+o")
        await tui.wait_for("$ seq -f 'part %g' 1 150")
