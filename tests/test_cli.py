from importlib.metadata import version

import pytest

from clinical_warrant import __version__
from clinical_warrant.interfaces.cli import main


def test_package_version_is_available() -> None:
    assert __version__ == version("clinical-warrant-poc")


def test_help_lists_supported_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--help"])

    assert error.value.code == 0
    output = capsys.readouterr().out
    assert "kb" in output
    assert "decide" not in output
    assert "evaluate" not in output
    assert "intake" not in output


def test_version_command_prints_installed_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--version"])

    assert error.value.code == 0
    assert capsys.readouterr().out.strip() == f"clinical-warrant {__version__}"


def test_knowledge_base_help_lists_supported_operations(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["kb", "--help"])

    assert error.value.code == 0
    output = capsys.readouterr().out
    assert "build" in output
    assert "merge" in output
    assert "validate" in output
