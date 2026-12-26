"""Let the real gcode command write files. The fake server plays the model."""

from conftest import Gcode, use_tool
from fake_server import FakeServer


def test_makes_a_new_file(gcode: Gcode, server: FakeServer):
    (tool_result,) = use_tool(
        gcode, server, "write", {"path": "hello.py", "content": 'print("你好")\n'}
    )

    assert tool_result["is_error"] is False
    assert "hello.py" in tool_result["content"]
    text = (gcode.project / "hello.py").read_text(encoding="utf-8")
    assert text == 'print("你好")\n'


def test_makes_the_folders_too(gcode: Gcode, server: FakeServer):
    (tool_result,) = use_tool(
        gcode, server, "write", {"path": "docs/api/index.md", "content": "# API\n"}
    )

    assert tool_result["is_error"] is False
    text = (gcode.project / "docs/api/index.md").read_text(encoding="utf-8")
    assert text == "# API\n"


def test_replaces_an_old_file(gcode: Gcode, server: FakeServer):
    file = gcode.project / "notes.txt"
    file.write_text("a much longer text than the new one\n", encoding="utf-8")

    use_tool(gcode, server, "write", {"path": "notes.txt", "content": "a\r\nb\n"})

    assert file.read_bytes() == b"a\r\nb\n"


def test_says_why_it_cannot_write(gcode: Gcode, server: FakeServer):
    (gcode.project / "docs").mkdir()

    (tool_result,) = use_tool(
        gcode, server, "write", {"path": "docs", "content": "text"}
    )

    assert tool_result["is_error"] is True
    assert tool_result["content"] == "docs is not a regular file"
