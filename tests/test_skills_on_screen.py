"""Skill warnings, reloading, and /skill:name in the TUI. The fake server plays the model."""

import threading

from conftest import Gcode, OpenTui, asked, read_session, session_path, write_skill
from fake_server import FakeServer

# Runs until the test writes the file "go"
WAIT_FOR_GO = "echo started; while [ ! -e go ]; do sleep 0.01; done; echo finished"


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


async def test_skill_command_sends_long_form_and_shows_as_typed(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    skill = write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        """---
name: release-notes
description: Write release notes from the git log.
disable-model-invocation: true
---

Read git log and write release notes.
""",
    )
    server.say("Done.")
    server.say("Also done.")
    server.say("No such skill.")

    async with open_tui() as tui:
        await tui.send("/skill:release-notes")
        await tui.wait_for("Done.")
        await tui.wait_for_end()

        await tui.send("/skill:release-notes for v0.2")
        await tui.wait_for("Also done.")
        await tui.wait_for_end()

        await tui.send("/skill:unknown")
        await tui.wait_for("No such skill.")
        await tui.wait_for_end()

        assert tui.talk == [
            "> /skill:release-notes",
            "Done.",
            "> /skill:release-notes for v0.2",
            "Also done.",
            "> /skill:unknown",
            "No such skill.",
        ]

    block = (
        f'<skill name="release-notes" location="{skill}">\n'
        f"References are relative to {skill.parent}.\n\n"
        "Read git log and write release notes.\n"
        "</skill>"
    )
    assert asked(server) == [block, f"{block}\n\nfor v0.2", "/skill:unknown"]


async def test_old_session_and_resume_show_skill_command_as_typed(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        """---
name: release-notes
description: Write release notes.
---

Read git log and write release notes.
""",
    )
    server.say("Notes for v0.2.")
    server.say("Notes for v0.3.")

    async with open_tui() as tui:
        await tui.send("/skill:release-notes for v0.2")
        await tui.wait_for("Notes for v0.2.")
        await tui.wait_for_end()
        picture = tui.picture

    # Opening again with --continue looks the same as when it happened
    async with open_tui(go_on=True) as tui:
        await tui.wait_for("Notes for v0.2.")
        await tui.wait_until(
            lambda: tui.picture == picture, "The old conversation looks different"
        )

    # /resume lists it as typed, and picks up the exact same conversation
    async with open_tui() as tui:
        await tui.send("/resume")
        await tui.wait_for("Enter to pick, Esc to leave")
        assert any(
            line.strip().endswith("   /skill:release-notes for v0.2")
            for line in tui.lines
        ), f"Skill command not shortened in /resume:\n{tui.screen}"
        await tui.press("enter")
        await tui.wait_until(
            lambda: tui.picture == picture, "The resumed conversation looks different"
        )
        await tui.send("Now v0.3")
        await tui.wait_for("Notes for v0.3.")
        await tui.wait_for_end()

    # The model still receives the full saved Skill text from the old Session
    first, second = asked(server)
    assert first.startswith('<skill name="release-notes" location="')
    assert first.endswith("Read git log and write release notes.\n</skill>\n\nfor v0.2")
    assert second == "Now v0.3"


async def test_edited_and_unreadable_skill_file_counts_at_once(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    skill = write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        "---\ndescription: Write release notes.\n---\n\nFirst version.\n",
    )
    server.say("Got second.")
    server.say("Got typed.")

    async with open_tui() as tui:
        skill.write_text(
            "---\ndescription: Write release notes.\n---\n\nSecond version.\n",
            encoding="utf-8",
        )
        await tui.send("/skill:release-notes")
        await tui.wait_for("Got second.")
        await tui.wait_for_end()

        skill.unlink()
        await tui.send("/skill:release-notes for v0.2")
        await tui.wait_for("Got typed.")
        await tui.wait_for_end()

        assert tui.talk == [
            "> /skill:release-notes",
            "Got second.",
            "> /skill:release-notes for v0.2",
            "Got typed.",
        ]

    first, second = asked(server)
    assert "Second version." in first
    assert "First version." not in first
    assert second == "/skill:release-notes for v0.2"


async def test_skill_command_during_a_run_waits_as_typed_and_expands_after_turn(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    skill = write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        "---\ndescription: Write release notes.\ndisable-model-invocation: true\n---\n\nOld text.\n",
    )
    server.call_tools(("bash", {"command": WAIT_FOR_GO}))
    server.say("Notes ready.")

    async with open_tui() as tui:
        await tui.send("Prepare release")
        await tui.wait_for("Running bash... ")
        await tui.send("/skill:release-notes for v0.2")
        await tui.wait_for('Waiting: "/skill:release-notes for v0.2"')
        assert "<skill" not in tui.screen

        # Even edits made while it waits count when the Turn ends
        skill.write_text(
            "---\ndescription: Write release notes.\ndisable-model-invocation: true\n---\n\nFresh text.\n",
            encoding="utf-8",
        )
        (gcode.project / "go").touch()
        await tui.wait_for("Notes ready.")
        await tui.wait_for_end()
        assert "Waiting:" not in tui.screen
        assert tui.talk[-2:] == ["> /skill:release-notes for v0.2", "Notes ready."]

    assert asked(server) == [
        "Prepare release",
        (
            f'<skill name="release-notes" location="{skill}">\n'
            f"References are relative to {skill.parent}.\n\n"
            "Fresh text.\n"
            "</skill>\n\n"
            "for v0.2"
        ),
    ]


async def test_waiting_skill_command_comes_back_as_typed_after_esc(
    open_tui: OpenTui, gcode: Gcode, server: FakeServer
):
    skill = write_skill(
        gcode.home / ".agents" / "skills" / "release-notes",
        "---\ndescription: Write release notes.\n---\n\nRead git log.\n",
    )
    never_sent = threading.Event()
    server.say("Hel", never_sent)
    server.say("Notes ready.")

    async with open_tui() as tui:
        await tui.send("Go")
        await tui.wait_for("Hel")
        await tui.send("/skill:release-notes")
        await tui.wait_for('Waiting: "/skill:release-notes"')
        await tui.press("escape")
        await tui.wait_for("Stopped.")
        await tui.wait_for_end()
        await tui.wait_until(
            lambda: "Waiting:" not in tui.screen, "The message still waits"
        )
        assert "<skill" not in tui.screen
        assert "Read git log." not in tui.screen
        # It is back in the input as typed; pressing Enter sends and expands it
        await tui.press("enter")
        await tui.wait_for("Notes ready.")
        await tui.wait_for_end()
        assert tui.talk[-2:] == ["> /skill:release-notes", "Notes ready."]
    never_sent.set()

    assert asked(server) == [
        "Go",
        (
            f'<skill name="release-notes" location="{skill}">\n'
            f"References are relative to {skill.parent}.\n\n"
            "Read git log.\n"
            "</skill>"
        ),
    ]
