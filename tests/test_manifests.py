"""Exercise the manifest commands with synthetic repository content."""

import subprocess
import sys
from http import HTTPStatus
from pathlib import Path
from textwrap import dedent

import pytest
import respx
from click.testing import CliRunner

from hackerrank_cli import main

_QUESTION_URL = "https://www.hackerrank.com/x/api/v3/questions/21"
_USAGE_ERROR = 2


def _make_manifests(*, tmp_path: Path) -> Path:
    """Create one question declaration."""
    _ = (tmp_path / "hackerrank-question.yml").write_text(
        data=dedent(
            text="""\
            version: 1
            question_id: '21'
            question_type: whiteboard
            name: Draw a map
            problem_statement: Draw a map of a fictional town.
            recommended_duration: 30
        """
        ),
        encoding="utf-8",
    )
    return tmp_path


def test_validate_manifests_offline(*, tmp_path: Path) -> None:
    """Local validation succeeds without a token."""
    manifests = _make_manifests(tmp_path=tmp_path)
    result = CliRunner().invoke(
        cli=main,
        args=["manifests", "validate", str(object=manifests)],
        env={"HACKERRANK_API_TOKEN": ""},
    )
    assert result.exit_code == 0, result.output
    assert "Validated 1 questions and 0 templates" in result.output


def test_invalid_manifests(*, tmp_path: Path) -> None:
    """Validation failure preserves the publisher exit status."""
    result = CliRunner().invoke(
        cli=main, args=["manifests", "validate", str(object=tmp_path)]
    )
    assert result.exit_code == 1
    assert "No HackerRank manifests found" in result.output


@pytest.mark.parametrize(
    argnames=("missing_module", "arguments", "exit_status", "expected"),
    argvalues=[
        ("hackerrank_manifests", ("--help",), 0, "questions"),
        (
            "hackerrank_manifests",
            ("manifests", "--help"),
            1,
            "Install hackerrank-manifests",
        ),
        (
            "ruamel.yaml",
            ("manifests", "--help"),
            1,
            "ModuleNotFoundError: import of ruamel.yaml halted",
        ),
    ],
)
def test_manifest_publisher_import(
    *,
    missing_module: str,
    arguments: tuple[str, ...],
    exit_status: int,
    expected: str,
) -> None:
    """Distinguish a missing publisher from a broken publisher on
    startup.
    """
    code = dedent(
        text="""\
        import runpy
        import sys

        sys.modules[sys.argv.pop(1)] = None
        runpy.run_module("hackerrank_cli", run_name="__main__")
        """
    )
    # The script and its arguments are fixed test data.
    result = subprocess.run(  # noqa: S603
        args=[sys.executable, "-c", code, missing_module, *arguments],
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == exit_status
    assert expected in result.stdout + result.stderr


def test_sync_requires_credentials(*, tmp_path: Path) -> None:
    """An empty token fails before any remote request."""
    manifests = _make_manifests(tmp_path=tmp_path)
    result = CliRunner().invoke(
        cli=main,
        args=["manifests", "sync", str(object=manifests)],
        env={"HACKERRANK_API_TOKEN": ""},
    )
    assert result.exit_code == _USAGE_ERROR
    assert "Set HACKERRANK_API_TOKEN" in result.output


@pytest.mark.parametrize(
    argnames=("status_code", "status", "expected"),
    argvalues=[
        (200, "active", "Published question 21"),
        (200, "archived", "only active questions can be synced"),
        (403, "active", "HackerRank request failed (HTTP 403)"),
    ],
)
def test_sync_manifest(
    *,
    tmp_path: Path,
    status_code: int,
    status: str,
    expected: str,
) -> None:
    """Successful and rejected syncs use the released publisher and
    SDK.
    """
    manifests = _make_manifests(tmp_path=tmp_path)
    with respx.mock(assert_all_called=True) as router:
        _ = router.get(url=_QUESTION_URL).respond(
            status_code=status_code,
            json={
                "id": "21",
                "name": "Earlier name",
                "type": "whiteboard",
                "status": status,
            },
        )
        if status == "active" and status_code == HTTPStatus.OK:
            _ = router.put(url=_QUESTION_URL + "/").respond(status_code=204)
        result = CliRunner().invoke(
            cli=main,
            args=["manifests", "sync", str(object=manifests)],
            env={"HACKERRANK_API_TOKEN": "synthetic-token"},
        )
    assert expected in result.output
    assert result.exit_code == (0 if expected.startswith("Published") else 1)


def test_manifests_expose_configured_source_commands() -> None:
    """The alias forwards commands and options from the installed
    publisher.
    """
    result = CliRunner().invoke(cli=main, args=["manifests", "sync", "--help"])

    assert result.exit_code == 0, result.output
    assert "--config" in result.output
    assert "--question-shard" in result.output


def test_manifests_with_no_arguments_shows_help() -> None:
    """Display the publisher's commands when no arguments are passed."""
    result = CliRunner().invoke(cli=main, args=["manifests"])

    assert result.exit_code == 0, result.output
    assert "publish-guidelines" in result.output
