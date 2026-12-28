"""The bash tool: runs a command and shows the model what it prints."""

import asyncio
import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from pydantic import BaseModel, Field

from gcode.agent.types import ToolUpdateCallback
from gcode.coding_agent.tools.command_output import FULL_OUTPUT_NOTE, CommandOutput
from gcode.coding_agent.tools.limits import MAX_KB, MAX_LINES
from gcode.coding_agent.types import ToolDefinition, ToolView


class BashArguments(BaseModel):
    command: str = Field(description="Bash command to run")
    timeout: int | None = Field(
        default=None,
        ge=1,
        description="Stop the command after this many seconds (default: no limit)",
    )


def create_bash_tool(
    cwd: Path, create_output_file: Callable[[], IO[bytes]]
) -> ToolDefinition:
    """Make a bash tool. Every command starts in `cwd`.

    Output that is too long for the model goes into a file from `create_output_file`.
    """

    async def execute(arguments: BashArguments, _: ToolUpdateCallback) -> str:
        problem = ""
        with CommandOutput(create_output_file) as output:
            try:
                exit_code = await _run_command(arguments, cwd, output)
                if exit_code != 0:
                    problem = f"Command exited with code {exit_code}"
            except TimeoutError:
                problem = f"Command timed out after {arguments.timeout} seconds"
            text = output.read_end() or "(no output)"
        if problem:
            raise RuntimeError(f"{text}\n\n{problem}")
        return text

    def view(arguments: BashArguments) -> ToolView:
        return ToolView(
            name="$",
            subject=arguments.command,
            details=FULL_OUTPUT_NOTE,
            shows_time=True,
        )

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
        view=view,
    )


async def _run_command(
    arguments: BashArguments, cwd: Path, output: CommandOutput
) -> int:
    """Run the command, add what it prints to `output`, and return its exit code.

    When it takes too long, or when this task is cancelled, stop the command first,
    with its whole process group. Then pass the TimeoutError or CancelledError on.
    """
    # asyncio can start programs too, but it can be cancelled halfway. Then it stops
    # bash and forgets what bash has started. Popen always tells us the process id.
    process = subprocess.Popen(  # noqa: ASYNC220
        ["bash", "-c", arguments.command],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # Starts a new process group, with the same id as the process. All that the
        # command starts is in it too, except for programs that make their own group.
        start_new_session=True,
    )
    assert process.stdout is not None
    copying = asyncio.create_task(_copy_output(process.stdout, output))
    try:
        async with asyncio.timeout(arguments.timeout):
            await asyncio.to_thread(process.wait)
        return await _wait_for_end(process, copying)
    except TimeoutError, asyncio.CancelledError:
        _stop_group(process.pid)
        await _wait_for_end(process, copying)
        raise
    finally:
        copying.cancel()


async def _copy_output(pipe: IO[bytes], output: CommandOutput) -> None:
    reader = asyncio.StreamReader()
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), pipe
    )
    try:
        while chunk := await reader.read(64 * 1024):
            output.add(chunk)
    finally:
        transport.close()


async def _wait_for_end(
    process: subprocess.Popen[bytes], copying: asyncio.Task[None]
) -> int:
    """Wait for the command and the rest of its output, and return the exit code."""
    exit_code = await asyncio.to_thread(process.wait)
    # A program that the command left in the background may keep the output open for
    # as long as it runs. So wait only a moment for the rest, and go on without it.
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(copying, timeout=1)
    return exit_code


def _stop_group(group_id: int) -> None:
    """Stop all processes of the group.

    This is not async on purpose. An abort may come while a command is being stopped
    because of its timeout, and that must not interrupt it.
    """
    # One signal can miss a process that is just being started. So send it again until
    # nobody is left to get it, for a second at most. Then the system answers with one
    # of these errors: macOS uses PermissionError as long as an ended process is listed.
    deadline = time.monotonic() + 1
    with contextlib.suppress(ProcessLookupError, PermissionError):
        while time.monotonic() < deadline:
            os.killpg(group_id, signal.SIGKILL)
            time.sleep(0.001)
