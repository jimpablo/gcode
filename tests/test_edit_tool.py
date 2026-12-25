"""Let the real gcode command edit files. The fake server plays the model."""

import pytest
from conftest import Gcode, provider, use_tool
from fake_server import FakeServer


def edit(old_text: str, new_text: str) -> dict[str, str]:
    return {"oldText": old_text, "newText": new_text}


def test_reads_then_edits_then_answers(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    file = gcode.project / "hello.py"
    file.write_text('name = "you"\nprint("Hi", name)\n', encoding="utf-8")
    arguments = {"path": "hello.py", "edits": [edit("Hi", "Hello")]}
    server.call_tools(("read", {"path": "hello.py"}))
    server.call_tools(("edit", arguments))
    server.say("It says Hello now.")

    result = gcode.run("Change Hi to Hello in hello.py")

    assert file.read_text(encoding="utf-8") == 'name = "you"\nprint("Hello", name)\n'
    assert result.returncode == 0
    assert result.stdout == "It says Hello now.\n"
    assert result.stderr == ""
    assert server.requests[2].body["messages"] == [
        {"role": "user", "content": "Change Hi to Hello in hello.py"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "call_1",
                    "name": "read",
                    "input": {"path": "hello.py"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": 'name = "you"\nprint("Hi", name)\n',
                    "is_error": False,
                }
            ],
        },
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "call_2", "name": "edit", "input": arguments}
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_2",
                    "content": "Successfully made 1 edit(s) in hello.py",
                    "is_error": False,
                }
            ],
        },
    ]


def test_edits_many_places_at_once(gcode: Gcode, server: FakeServer):
    file = gcode.project / "colors.txt"
    file.write_text("red\ngreen\nblue\n", encoding="utf-8")

    # Not in the order of the file. And the first edit adds a second "red", which does
    # not matter: only the original file counts.
    edits = [edit("blue", "dark red"), edit("red", "pink"), edit("green", "lime")]
    (tool_result,) = use_tool(
        gcode, server, "edit", {"path": "colors.txt", "edits": edits}
    )

    assert tool_result["is_error"] is False
    assert file.read_text(encoding="utf-8") == "pink\nlime\ndark red\n"


@pytest.mark.parametrize(
    ("bad_edit", "reason"),
    [
        (edit("yellow", "gold"), "not found"),
        # Twice, and the two places even share a letter
        (edit("ana", "ANA"), "more than once"),
        (edit("apple\nban", "gold"), "overlap"),
    ],
)
def test_one_bad_edit_changes_nothing(
    gcode: Gcode, server: FakeServer, bad_edit: dict[str, str], reason: str
):
    file = gcode.project / "fruit.txt"
    file.write_text("apple\nbanana\ncherry\n", encoding="utf-8")

    edits = [edit("apple", "pear"), bad_edit]
    (tool_result,) = use_tool(
        gcode, server, "edit", {"path": "fruit.txt", "edits": edits}
    )

    assert file.read_text(encoding="utf-8") == "apple\nbanana\ncherry\n"
    assert tool_result["is_error"] is True
    # The model learns which edit is wrong, and why
    assert "edits[1]" in tool_result["content"]
    assert reason in tool_result["content"]


def test_empty_edits_are_errors(gcode: Gcode, server: FakeServer):
    file = gcode.project / "fruit.txt"
    file.write_text("apple\n", encoding="utf-8")

    no_edits, no_old_text = use_tool(
        gcode,
        server,
        "edit",
        {"path": "fruit.txt", "edits": []},
        {"path": "fruit.txt", "edits": [edit("", "pear")]},
    )

    assert file.read_text(encoding="utf-8") == "apple\n"
    assert no_edits["is_error"] is True
    assert "at least 1 item" in no_edits["content"]
    assert no_old_text["is_error"] is True
    assert "at least 1 character" in no_old_text["content"]


def test_line_ends_stay_as_they_are(gcode: Gcode, server: FakeServer):
    # The first two lines end like on Windows, the others do not. The lone \r is from
    # a progress bar.
    file = gcode.project / "mixed.txt"
    file.write_bytes(b"one\r\ntwo\r\n10%\r99%\nfour\nfive")

    # Models write \n, no matter what the file has
    edits = [edit("one\ntwo", "1\n2\n2b"), edit("four\n", "4\n4b\n")]
    (tool_result,) = use_tool(
        gcode, server, "edit", {"path": "mixed.txt", "edits": edits}
    )

    assert tool_result["is_error"] is False
    assert file.read_bytes() == b"1\r\n2\r\n2b\r\n10%\r99%\n4\n4b\nfive"


def test_model_can_copy_windows_line_ends(gcode: Gcode, server: FakeServer):
    file = gcode.project / "windows.txt"
    file.write_bytes(b"one\r\ntwo\r\nthree")

    # The last line has no end of its own, so its new lines end like the ones before
    edits = [edit("one\r\ntwo\r\n", "1\r\n2\r\n"), edit("three", "3\n4")]
    use_tool(gcode, server, "edit", {"path": "windows.txt", "edits": edits})

    assert file.read_bytes() == b"1\r\n2\r\n3\r\n4"


def test_edit_that_changes_nothing_is_an_error(gcode: Gcode, server: FakeServer):
    file = gcode.project / "windows.txt"
    file.write_bytes(b"one\r\ntwo\r\n")

    # An edit keeps the line ends, so the second one cannot change anything either
    same_text, other_line_ends = use_tool(
        gcode,
        server,
        "edit",
        {"path": "windows.txt", "edits": [edit("one", "one")]},
        {"path": "windows.txt", "edits": [edit("one\r\ntwo", "one\ntwo")]},
    )

    assert file.read_bytes() == b"one\r\ntwo\r\n"
    for tool_result in (same_text, other_line_ends):
        assert tool_result["is_error"] is True
        assert tool_result["content"] == "No changes made to windows.txt"
