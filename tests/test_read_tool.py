"""Let the real gcode command read files. The fake server plays the model."""

from typing import Any

from conftest import Gcode, provider
from fake_server import FakeServer


def test_reads_a_file_before_it_answers(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    (gcode.project / "hello.py").write_text('print("Hi")\n', encoding="utf-8")
    server.call_tools(("read", {"path": "hello.py"}))
    server.say("It prints Hi.")

    result = gcode.run("What does hello.py do?")

    assert result.returncode == 0
    assert result.stdout == "It prints Hi.\n"
    assert result.stderr == (
        "read hello.py ... ok\nTokens: 2 input, 2 output, 0 cache read, 0 cache write\n"
    )
    assert server.requests[1].body["messages"] == [
        {"role": "user", "content": "What does hello.py do?"},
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
                    "content": 'print("Hi")\n',
                    "is_error": False,
                }
            ],
        },
    ]


def test_missing_file_does_not_stop_the_run(gcode: Gcode, server: FakeServer):
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(("read", {"path": "missing.py"}))
    server.say("There is no such file.")

    result = gcode.run("What does missing.py do?")

    assert result.returncode == 0
    assert result.stdout == "There is no such file.\n"
    assert "read missing.py ... failed: " in result.stderr
    (tool_result,) = server.requests[1].body["messages"][-1]["content"]
    assert tool_result["is_error"] is True
    assert "No such file" in tool_result["content"]


def read(
    gcode: Gcode, server: FakeServer, *calls: dict[str, Any]
) -> list[dict[str, Any]]:
    """Let the model use read with these arguments, and return what it gets back."""
    gcode.write_models({"fake": provider(server, "model")})
    server.call_tools(*[("read", arguments) for arguments in calls])
    server.say("Done")
    result = gcode.run("Go")
    assert result.returncode == 0
    return server.requests[1].body["messages"][-1]["content"]


def test_reads_a_part_of_a_file(gcode: Gcode, server: FakeServer):
    text = "one\ntwo\nthree\nfour\n"
    (gcode.project / "numbers.txt").write_text(text, encoding="utf-8")

    from_line_3, first_2_lines, lines_2_to_3 = read(
        gcode,
        server,
        {"path": "numbers.txt", "offset": 3},
        {"path": "numbers.txt", "limit": 2},
        {"path": "numbers.txt", "offset": 2, "limit": 2},
    )

    assert from_line_3["content"] == "three\nfour\n"
    assert first_2_lines["content"] == (
        "one\ntwo\n\n[Showing lines 1-2 of 4. Use offset=3 to continue.]"
    )
    assert lines_2_to_3["content"] == (
        "two\nthree\n\n[Showing lines 2-3 of 4. Use offset=4 to continue.]"
    )


def test_line_ends_stay_as_they_are(gcode: Gcode, server: FakeServer):
    # Progress bars use a lone \r. Like for grep -n, it does not start a new line.
    (gcode.project / "build.log").write_bytes(b"10%\r99%\ndone\r\n")

    whole, second_line = read(
        gcode, server, {"path": "build.log"}, {"path": "build.log", "offset": 2}
    )

    assert whole["content"] == "10%\r99%\ndone\r\n"
    assert second_line["content"] == "done\r\n"


def test_shows_at_most_2000_lines(gcode: Gcode, server: FakeServer):
    text = "".join(f"line {number}\n" for number in range(1, 2502))
    (gcode.project / "long.txt").write_text(text, encoding="utf-8")

    by_default, asked_for_more, the_rest = read(
        gcode,
        server,
        {"path": "long.txt"},
        {"path": "long.txt", "limit": 9000},
        {"path": "long.txt", "offset": 2001},
    )

    assert by_default["content"].startswith("line 1\nline 2\n")
    assert by_default["content"].endswith(
        "\nline 2000\n\n[Showing lines 1-2000 of 2501. Use offset=2001 to continue.]"
    )
    assert asked_for_more["content"] == by_default["content"]
    assert the_rest["content"].startswith("line 2001\n")
    assert the_rest["content"].endswith("\nline 2501\n")


def test_shows_at_most_50_kb(gcode: Gcode, server: FakeServer):
    # 342 characters, but 1024 bytes: each 你 takes 3
    line = "你" * 341 + "\n"
    (gcode.project / "wide.txt").write_text(line * 60, encoding="utf-8")

    (tool_result,) = read(gcode, server, {"path": "wide.txt"})

    assert tool_result["content"] == (
        line * 50 + "\n[Showing lines 1-50 of 60. Use offset=51 to continue.]"
    )


def test_line_that_is_too_long_shows_its_beginning(gcode: Gcode, server: FakeServer):
    # 60,000 bytes: 50KB is room for 17,066 of these characters, and a bit
    long_line = "你" * 20_000
    (gcode.project / "only.txt").write_text(long_line, encoding="utf-8")
    (gcode.project / "first.txt").write_text(f"{long_line}\nlast", encoding="utf-8")

    only, first = read(gcode, server, {"path": "only.txt"}, {"path": "first.txt"})

    assert only["content"] == "你" * 17_066 + "\n\n[Line 1 is cut after 50KB.]"
    assert first["content"] == (
        "你" * 17_066
        + "\n\n[Line 1 is cut after 50KB. "
        + "Showing lines 1-1 of 2. Use offset=2 to continue.]"
    )


def test_says_what_is_wrong(gcode: Gcode, server: FakeServer):
    (gcode.project / "short.txt").write_text("one\ntwo\n", encoding="utf-8")
    (gcode.project / "picture.png").write_bytes(b"\x89PNG\r\n")

    past_the_end, not_text = read(
        gcode, server, {"path": "short.txt", "offset": 3}, {"path": "picture.png"}
    )

    assert past_the_end["is_error"] is True
    assert "2 lines" in past_the_end["content"]
    assert not_text["is_error"] is True
    assert "utf-8" in not_text["content"]


def test_empty_file_is_not_an_error(gcode: Gcode, server: FakeServer):
    (gcode.project / "empty.txt").touch()

    (tool_result,) = read(gcode, server, {"path": "empty.txt"})

    assert tool_result["is_error"] is False
    assert tool_result["content"] == ""


def test_reads_files_outside_the_project(gcode: Gcode, server: FakeServer):
    gcode.env["HOME"] = str(gcode.settings)
    notes = gcode.settings / "notes.txt"
    notes.write_text("I am home", encoding="utf-8")

    from_home, absolute = read(
        gcode, server, {"path": "~/notes.txt"}, {"path": str(notes)}
    )

    assert from_home["content"] == "I am home"
    assert absolute["content"] == "I am home"
