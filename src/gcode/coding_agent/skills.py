"""Finds and reads the Skills, where the user writes instructions for one kind of work."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from gcode.coding_agent.paths import project_folders

# A YAML block at the start of SKILL.md, between two --- lines
OPENING_FRONTMATTER = re.compile(r"^---[ \t]*\n")
FRONTMATTER = re.compile(r"^---[ \t]*\n(.*?\n)?---[ \t]*(?:\n|$)", re.DOTALL)
SKILL_PREFIX = "/skill:"
# "/skill:name", optionally followed by more text after a space or line break
SKILL_MESSAGE = re.compile(rf"^{SKILL_PREFIX}(\S+)(?:\s+(.*))?\Z", re.DOTALL)
# What `expand_skill_message` writes into the message for the model and Session
SKILL_BLOCK = re.compile(
    r'^<skill name="([^"]+)" location="[^\n]+">\n.*?\n</skill>(?:\n\n(.+))?\Z',
    re.DOTALL,
)


class _SkipSkill(Exception):
    """A Skill file is broken and has to be skipped, with a reason for the user."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path
    disable_model_invocation: bool


def load_skills(cwd: Path) -> tuple[list[Skill], list[str]]:
    """Read the Skills that apply in `cwd`. Closest folder first, then ~/.agents/skills."""
    skills: list[Skill] = []
    warnings: list[str] = []
    seen_names: set[str] = set()
    for folder in _skill_roots(cwd):
        for entry in sorted(folder.iterdir(), key=lambda path: path.name):
            skill_file = entry / "SKILL.md"
            if not entry.is_dir() or not skill_file.is_file():
                continue
            try:
                skill = _read_skill(skill_file)
            except _SkipSkill as error:
                warnings.append(f"Skipped {skill_file}: {error}")
                continue
            if skill.name not in seen_names:
                seen_names.add(skill.name)
                skills.append(skill)
    return skills, warnings


def expand_skill_message(text: str, skills: Sequence[Skill]) -> str:
    """Turn `/skill:name ...` into the Skill's text for the model, or leave it as is."""
    match = SKILL_MESSAGE.match(text)
    if match is None:
        return text
    name = match.group(1)
    rest = (match.group(2) or "").strip()
    skill = next((skill for skill in skills if skill.name == name), None)
    if skill is None:
        return text
    try:
        # Read now, so an edited file counts at once
        raw = skill.path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return text
    frontmatter = FRONTMATTER.match(raw)
    body = raw[frontmatter.end() :] if frontmatter is not None else raw
    body = body.strip()
    block = (
        f'<skill name="{skill.name}" location="{skill.path}">\n'
        f"References are relative to {skill.path.parent}.\n\n"
        f"{body}\n"
        "</skill>"
    )
    return f"{block}\n\n{rest}" if rest else block


def shorten_skill_message(text: str) -> str:
    """Turn an expanded Skill message back into `/skill:name ...` for the screen."""
    match = SKILL_BLOCK.match(text)
    if match is None:
        return text
    name, rest = match.group(1), match.group(2)
    return f"{SKILL_PREFIX}{name} {rest}" if rest else f"{SKILL_PREFIX}{name}"


def _skill_roots(cwd: Path) -> list[Path]:
    """List the existing .agents/skills folders to search, closest to `cwd` first."""
    candidates = [
        folder / ".agents" / "skills" for folder in reversed(project_folders(cwd))
    ]
    candidates.append(Path.home() / ".agents" / "skills")
    roots: list[Path] = []
    seen: set[Path] = set()
    for folder in candidates:
        if not folder.is_dir():
            continue
        real_folder = folder.resolve()
        if real_folder not in seen:
            seen.add(real_folder)
            roots.append(folder)
    return roots


def _read_skill(path: Path) -> Skill:
    try:
        # utf-8-sig strips a BOM if present; errors="replace" avoids decode crashes
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as error:
        raise _SkipSkill(error.strerror or str(error)) from error

    match = FRONTMATTER.match(text)
    if match is not None:
        try:
            data = yaml.safe_load(match.group(1) or "")
        except yaml.YAMLError as error:
            raise _SkipSkill(_describe_yaml_error(error)) from error
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise _SkipSkill("YAML frontmatter must be key-value pairs")
    elif OPENING_FRONTMATTER.match(text):
        raise _SkipSkill("YAML frontmatter is not closed")
    else:
        data = {}

    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        raise _SkipSkill("it has no description")
    raw_name = data.get("name")
    name = (
        raw_name.strip()
        if isinstance(raw_name, str) and raw_name.strip()
        else path.parent.name
    )
    return Skill(
        name=name,
        description=description.strip(),
        path=path,
        disable_model_invocation=data.get("disable-model-invocation") is True,
    )


def _describe_yaml_error(error: yaml.YAMLError) -> str:
    if isinstance(error, yaml.MarkedYAMLError) and error.problem:
        if error.problem_mark:
            # Line 1 of SKILL.md is the opening "---"
            line = error.problem_mark.line + 2
            return f"YAML error on line {line}: {error.problem}"
        return f"YAML error: {error.problem}"
    return f"YAML error: {error}"
