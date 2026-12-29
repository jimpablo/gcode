"""Give the real gcode command text from a file or from another command."""

import signal
import subprocess

import pytest
from conftest import GCODE, Gcode, asked, provider, write_skill
from fake_server import FakeServer


@pytest.mark.parametrize("args", [[], ["-p"]])
def test_text_alone_is_the_prompt(gcode: Gcode, server: FakeServer, args: list[str]):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    # Some editors put the invisible \ufeff at the start of a file
    result = gcode.run(*args, stdin="\ufeff\n  Say 你好\n\n  and bye \n\n".encode())

    assert result.returncode == 0
    assert result.stdout == "Hello.\n"
    assert result.stderr == ""
    assert asked(server) == ["Say 你好\n\n  and bye"]


@pytest.mark.parametrize("args", [[], ["-p"]])
def test_text_goes_below_the_prompt(gcode: Gcode, server: FakeServer, args: list[str]):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Fine.")

    result = gcode.run(*args, "Review this", stdin=b"\n-old\n+new\n")

    assert result.returncode == 0
    assert result.stdout == "Fine.\n"
    assert asked(server) == ["Review this\n\n-old\n+new"]


def test_text_works_when_going_on_with_a_session(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    for reply in ("Hello.", "Fine.", "Bye."):
        server.say(reply)

    gcode.run("Say hi")
    gcode.run("-c", "Review this", stdin=b"+new")
    result = gcode.run("-p", "-c", stdin=b"Say bye")

    assert result.stdout == "Bye.\n"
    assert asked(server) == ["Say hi", "Review this\n\n+new", "Say bye"]


def test_skill_gets_the_text(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    folder = gcode.project / ".agents" / "skills" / "review"
    write_skill(folder, "---\ndescription: Reviews\n---\nLook for bugs.\n")
    server.say("No bugs.")

    result = gcode.run("/skill:review", stdin=b"-old\n+new\n")

    assert result.stdout == "No bugs.\n"
    (message,) = asked(server)
    assert message.startswith('<skill name="review"')
    assert message.endswith("\n\nLook for bugs.\n</skill>\n\n-old\n+new")


def test_blank_text_does_not_count(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    alone = gcode.run(stdin=b" \n\t")
    below_a_prompt = gcode.run("Say hi", stdin=b" \n\t")

    assert alone.returncode == 1
    assert alone.stderr.startswith("Error: There is no prompt.")
    assert below_a_prompt.returncode == 0
    assert asked(server) == ["Say hi"]


def test_bad_bytes_do_not_break_the_session(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")
    server.say("Bye.")

    # As text in Latin-1, and half of a Chinese character
    first = gcode.run(stdin=b"caf\xe9 and \xe4\xbd")
    second = gcode.run("-c", "Say bye")

    assert first.returncode == 0
    assert second.returncode == 0
    assert asked(server) == ["caf\ufffd and \ufffd", "Say bye"]


def test_blank_prompt_is_an_error_even_with_text(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})

    # An open pipe: gcode does not wait for its end
    process = gcode.start("-p", " ", stdin=subprocess.PIPE)

    assert process.wait(timeout=20) == 1
    assert process.stderr is not None
    assert process.stderr.read().startswith("Error: There is no prompt.")


# Closed, or only open for writing, as nohup does it on Linux
@pytest.mark.parametrize("stdin", ["<&-", "0>/dev/null"])
def test_stdin_that_cannot_be_read_counts_as_empty(
    gcode: Gcode, server: FakeServer, stdin: str
):
    gcode.write_models({"fake": provider(server, "model")})
    server.say("Hello.")

    def run(prompt: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", "-c", f"'{GCODE}' {prompt} {stdin}"],
            cwd=gcode.cwd,
            env=gcode.env,
            capture_output=True,
            text=True,
            check=False,
        )

    with_prompt = run("'Say hi'")
    without = run("")

    assert with_prompt.stderr == ""
    assert with_prompt.stdout == "Hello.\n"
    assert asked(server) == ["Say hi"]
    assert without.returncode == 1
    assert without.stderr.startswith("Error: There is no prompt.")


def test_ctrl_c_ends_the_wait_for_text(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    process = gcode.start("Review this", stdin=subprocess.PIPE)
    assert process.stdin is not None
    # More than fits into a pipe. So when all is written, gcode is reading.
    process.stdin.write("x" * 1_000_000)
    process.stdin.flush()
    process.send_signal(signal.SIGINT)
    stdout, stderr = process.communicate(timeout=20)

    assert process.returncode == 130
    assert stdout == ""
    assert stderr == ""
