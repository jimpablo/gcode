"""What read, write and edit have in common."""

import asyncio
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import Gcode, use_tool
from fake_server import FakeServer

from gcode.coding_agent.tools.edit import create_edit_tool
from gcode.coding_agent.tools.read import create_read_tool
from gcode.coding_agent.tools.write import create_write_tool
from gcode.coding_agent.types import ToolDefinition

EDITS = [{"oldText": "old", "newText": "new"}]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [("read", {}), ("write", {"content": "new"}), ("edit", {"edits": EDITS})],
)
def test_refuses_a_file_that_may_never_end(
    gcode: Gcode, server: FakeServer, name: str, arguments: dict[str, Any]
):
    # Reading a named pipe waits until another program writes something
    os.mkfifo(gcode.project / "pipe")

    (tool_result,) = use_tool(gcode, server, name, {"path": "pipe", **arguments})

    assert tool_result["is_error"] is True
    assert tool_result["content"] == "pipe is not a regular file"


@pytest.mark.parametrize(
    ("create_tool", "arguments"),
    [
        (create_read_tool, {}),
        (create_write_tool, {"content": "new"}),
        (create_edit_tool, {"edits": EDITS}),
    ],
)
def test_ctrl_c_gets_through_while_a_file_tool_is_busy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    create_tool: Callable[[Path], ToolDefinition],
    arguments: dict[str, Any],
):
    (tmp_path / "file").write_text("old", encoding="utf-8")
    tool = create_tool(tmp_path)
    something_else_ran = threading.Event()
    open_file = Path.open

    def open_slowly(*args: Any, **kwargs: Any) -> Any:
        assert something_else_ran.wait(timeout=5), "Nothing else can run meanwhile"
        return open_file(*args, **kwargs)

    monkeypatch.setattr(Path, "open", open_slowly)

    async def use_tool_and_run_something_else() -> None:
        parsed = tool.parameters.model_validate({"path": "file", **arguments})
        working = asyncio.ensure_future(tool.execute(parsed, lambda _: None))
        await asyncio.sleep(0)
        something_else_ran.set()
        await working

    asyncio.run(use_tool_and_run_something_else())
