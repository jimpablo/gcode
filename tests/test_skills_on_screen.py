"""Skill warnings and reloading in the TUI. The fake server plays the model."""

from pathlib import Path

from conftest import Gcode, OpenTui, read_session, session_path
from fake_server import FakeServer


def write_skill(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "SKILL.md"
    path.write_text(text, encoding="utf-8")
    return path


async def test_broken_skill_warning_shows_at_start_without_reaching_the_model(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    broken = write_skill(
        gcode.home / ".agents" / "skills" / "old",
        "---\nname: old\n---\n",
    )
    server.say("Hello.")

    async with open_tui() as tui:
        await tui.wait_for("it has no description")
        assert "Warning: Skipped " in " ".join(tui.talk)
        assert str(broken) in "".join(tui.talk)
        await tui.send("Say hi")
        await tui.wait_for("Hello.")
        await tui.wait_for_end()

    assert server.requests[-1].body["messages"] == [
        {"role": "user", "content": "Say hi"}
    ]
    saved = session_path(gcode).read_text(encoding="utf-8")
    assert "Warning:" not in saved
    assert "it has no description" not in saved


async def test_continue_shows_warning_below_old_messages(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.say("First answer.")
    assert gcode.run("First question").returncode == 0
    broken = write_skill(
        gcode.project / ".agents" / "skills" / "broken",
        "---\ndescription: Use when: oops\n---\n",
    )
    server.say("Second answer.")

    async with open_tui(go_on=True) as tui:
        await tui.wait_for("YAML")
        answer_row = tui.talk.index("First answer.")
        below = tui.talk[answer_row + 1 :]
        assert tui.talk[: answer_row + 1] == ["> First question", "First answer."]
        assert "Warning: Skipped " in " ".join(below)
        assert str(broken) in "".join(below)
        await tui.send("Second question")
        await tui.wait_for("Second answer.")
        await tui.wait_for_end()

    assert [m["content"] for m in server.requests[-1].body["messages"]] == [
        "First question",
        [{"type": "text", "text": "First answer."}],
        "Second question",
    ]
    assert "Warning:" not in session_path(gcode).read_text(encoding="utf-8")


async def test_new_looks_for_skills_again(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.say("One.")
    server.say("Two.")
    server.say("Three.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("One.")
        await tui.wait_for_end()

        write_skill(
            gcode.project / ".agents" / "skills" / "added",
            "---\ndescription: Added later.\n---\n",
        )
        broken = write_skill(
            gcode.project / ".agents" / "skills" / "old",
            "---\nname: old\n---\n",
        )
        await tui.send("/new")
        await tui.wait_for("it has no description")
        assert str(broken) in "".join(tui.talk)

        await tui.send("Go")
        await tui.wait_for("Two.")
        await tui.wait_for_end()

        # Fix the broken Skill and start fresh again
        broken.write_text("---\ndescription: Fixed now.\n---\n", encoding="utf-8")
        await tui.send("/new")
        await tui.wait_until(lambda: tui.talk == [], "The warning is still on screen")

        await tui.send("Go")
        await tui.wait_for("Three.")
        await tui.wait_for_end()

    first, second, third = [request.body["system"] for request in server.requests]
    assert "available_skills" not in first
    assert "<name>added</name>" in second
    assert "<name>old</name>" not in second
    assert "<name>added</name>" in third
    assert "<name>old</name>" in third


async def test_resume_looks_for_skills_again_and_shows_warning_below_old_messages(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    server.say("Old answer.")
    assert gcode.run("Old question").returncode == 0
    server.say("New answer.")

    async with open_tui() as tui:
        write_skill(
            gcode.project / ".agents" / "skills" / "fresh",
            "---\ndescription: Added before resume.\n---\n",
        )
        broken = write_skill(
            gcode.home / ".agents" / "skills" / "bad",
            "---\nname: bad\n---\n",
        )
        await tui.send("/resume")
        await tui.wait_for("Old question")
        await tui.press("enter")
        await tui.wait_for("it has no description")

        answer_row = tui.talk.index("Old answer.")
        below = tui.talk[answer_row + 1 :]
        assert tui.talk[: answer_row + 1] == ["> Old question", "Old answer."]
        assert "Warning: Skipped " in " ".join(below)
        assert str(broken) in "".join(below)

        await tui.send("Go on")
        await tui.wait_for("New answer.")
        await tui.wait_for_end()

    request = server.requests[-1].body
    assert "<name>fresh</name>" in request["system"]
    assert [m["content"] for m in request["messages"]] == [
        "Old question",
        [{"type": "text", "text": "Old answer."}],
        "Go on",
    ]
    lines = read_session(gcode)
    assert all("Warning:" not in str(line) for line in lines)
