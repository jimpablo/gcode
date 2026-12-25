"""The bash tool: runs a command and shows the model what it prints."""

import asyncio
import contextlib
import os
import shutil
import signal
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from typing import IO, BinaryIO

from pydantic import BaseModel, Field

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent.tools.limits import MAX_KB, MAX_LINES
from gcode.coding_agent.types import ToolDefinition


class BashArguments(BaseModel):
    command: str = Field(description="Bash command to run")
    timeout: int | None = Field(
        default=None,
        ge=1,
        description="Stop the command after this many seconds (default: no limit)",
    )


def create_bash_tool(cwd: Path) -> ToolDefinition:
    """Make a bash tool. Every command starts in `cwd`."""

    async def execute(arguments: BashArguments, _: ToolUpdateCallback) -> str:
        # The output can be huge, so it goes to a file and not into memory
        with TemporaryFile() as output:
            problem = ""
            try:
                exit_code = await _run_command(arguments, cwd, output)
                if exit_code != 0:
                    problem = f"Command exited with code {exit_code}"
            except TimeoutError:
                problem = f"Command timed out after {arguments.timeout} seconds"
            text = _read_end(output) or "(no output)"
        if problem:
            raise RuntimeError(f"{text}\n\n{problem}")
        return text

    return ToolDefinition(
        name="bash",
        description=(
            "Run a bash command. Every command starts in the current folder. "
            f"Shows at most the last {MAX_LINES} lines or {MAX_KB}KB of the output, "
            "and saves longer output to a file. "
            "Send the output of a background program to a file, or it may break."
        ),
        parameters=BashArguments,
        execute=execute,
        prompt_guidelines=[
            "Use bash to find files and to search in them, with ls, find and grep."
        ],
    )


async def _run_command(arguments: BashArguments, cwd: Path, output: BinaryIO) -> int:
    """Run the command, copy what it prints to `output`, and return its exit code.

    When it takes too long, or when this task is cancelled, stop the command and
    everything it started. Only then pass the TimeoutError or CancelledError on.
    """
    # asyncio can start programs too, but it can be cancelled halfway. Then it stops
    # bash and forgets what bash has started. Popen always tells us the process id.
    process = subprocess.Popen(  # noqa: ASYNC220
        ["bash", "-c", arguments.command],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # Puts the command and all that it starts in one new process group
        start_new_session=True,
    )
    assert process.stdout is not None
    copying = asyncio.create_task(_copy_output(process.stdout, output))
    try:
        async with asyncio.timeout(arguments.timeout):
            await asyncio.to_thread(process.wait)
        return await _finish(process, copying)
    except TimeoutError, asyncio.CancelledError:
        # There may be nothing left to stop. macOS then says "permission denied"
        # when the processes have ended, but nobody has asked for their exit code yet.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        await _finish(process, copying)
        raise


async def _copy_output(pipe: IO[bytes], output: BinaryIO) -> None:
    reader = asyncio.StreamReader()
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), pipe
    )
    try:
        while chunk := await reader.read(64 * 1024):
            output.write(chunk)
    finally:
        transport.close()


async def _finish(process: subprocess.Popen[bytes], copying: asyncio.Task) -> int:
    """Wait for the command and the rest of its output, and return the exit code."""
    exit_code = await asyncio.to_thread(process.wait)
    # A program that the command left in the background may keep the output open for
    # as long as it runs. So wait only a moment for the rest, and go on without it.
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(copying, timeout=1)
    return exit_code


def _read_end(output: BinaryIO) -> str:
    """Return the end of the output. If that is not all, save all of it to a file."""
    max_bytes = MAX_KB * 1024
    output.seek(0)
    total = sum(1 for _ in output)
    size = output.tell()
    if total <= MAX_LINES and size <= max_bytes:
        output.seek(0)
        return _to_text(output.read().removesuffix(b"\n"))

    # Start one byte early. The first piece is then a line that is cut, or the empty
    # end of the line before. Either way it has to go.
    output.seek(max(0, size - max_bytes - 1))
    end = output.read().removesuffix(b"\n")
    lines = end.split(b"\n")[1:][-MAX_LINES:]
    if any(lines):
        text = _to_text(b"\n".join(lines))
        shown = f"lines {total - len(lines) + 1}-{total} of {total}"
    else:
        # The last line alone is too long, so show its end
        text = _to_text(end[-max_bytes:])
        shown = f"the last {MAX_KB}KB"

    output.seek(0)
    with NamedTemporaryFile(
        prefix="gcode-bash-", suffix=".log", delete=False
    ) as full_output:
        shutil.copyfileobj(output, full_output)
    return f"{text}\n\n[Showing {shown}. Full output: {full_output.name}]"


def _to_text(output: bytes) -> str:
    # Commands can print anything. A byte that is not text becomes \ufffd.
    return output.decode(errors="replace")
