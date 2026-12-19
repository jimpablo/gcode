import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from gcode_coding.cli import app

runner = CliRunner()

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_prints_usage_and_exits_0(flag: str) -> None:
    result = runner.invoke(app, [flag])

    assert result.exit_code == 0
    assert "Usage:" in result.stdout


@pytest.mark.parametrize("flag", ["-V", "--version"])
def test_version_prints_the_declared_version_and_exits_0(flag: str) -> None:
    declared = tomllib.loads(PYPROJECT.read_text())["project"]["version"]

    result = runner.invoke(app, [flag])

    assert result.exit_code == 0
    assert result.stdout == f"gcode {declared}\n"


def test_unknown_option_is_a_usage_error_with_exit_code_2() -> None:
    result = runner.invoke(app, ["--no-such-option"])

    assert result.exit_code == 2
    assert result.stdout == ""
    assert "No such option" in result.stderr
