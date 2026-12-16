"""Check special files and POSIX permissions when preparing uploads."""

import os
import stat
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from click.testing import CliRunner

from hackerrank_cli import create_cli
from tests.test_cli import recording_transport


def test_special_file_rejected(*, tmp_path: Path) -> None:
    """Reject pipes before copying, avoiding a blocking read."""
    if sys.platform != "win32":
        os.mkfifo(path=tmp_path / "pipe")
    else:
        pytest.skip(reason="Windows has no POSIX FIFO")
    transport = recording_transport(status=200, failure=None)
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=[
            "questions",
            "upload",
            "123456",
            "--directory",
            str(object=tmp_path),
            "--dry-run",
        ],
    )
    assert result.exit_code == 1
    assert "Only regular files are supported" in result.output
    assert transport.requests == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions")
@pytest.mark.parametrize(argnames="mode", argvalues=["directory", "file"])
def test_unreadable_file(*, mode: str, tmp_path: Path) -> None:
    """A real permissions failure prevents credentials and mutation."""
    source = tmp_path / "main.py"
    _ = source.write_text(data="pass")
    original = stat.S_IMODE(source.stat().st_mode)
    source.chmod(mode=0)
    try:
        transport = recording_transport(status=200, failure=None)
        path = tmp_path if mode == "directory" else source
        result = CliRunner().invoke(
            cli=create_cli(transport=transport),
            args=[
                "questions",
                "upload",
                "123456",
                f"--{mode}",
                str(object=path),
            ],
            env={"HACKERRANK_API_TOKEN": None},
        )
        assert result.exit_code == 1
        assert (
            result.output
            == "Error: Could not prepare upload files (PermissionError).\n"
        )
        assert transport.requests == []
    finally:
        source.chmod(mode=original)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions")
@pytest.mark.parametrize(argnames="mode", argvalues=["directory", "file"])
def test_executable_mode_preserved(*, mode: str, tmp_path: Path) -> None:
    """Project archives retain executable bits for startup scripts."""
    source = tmp_path / "start.sh"
    _ = source.write_bytes(data=b"#!/bin/sh\nexit 0\n")
    source.chmod(mode=0o755)
    transport = recording_transport(status=200, failure=None)
    path = tmp_path if mode == "directory" else source
    result = CliRunner().invoke(
        cli=create_cli(transport=transport),
        args=["questions", "upload", "123456", f"--{mode}", str(object=path)],
        env={"HACKERRANK_API_TOKEN": "synthetic-secret"},
    )
    assert result.exit_code == 0, result.output
    [(_, _, _, files)] = transport.requests
    assert files is not None
    with ZipFile(file=BytesIO(initial_bytes=files["file"][1])) as archive:
        expected_mode = 0o755
        assert (
            stat.S_IMODE(archive.getinfo(name="start.sh").external_attr >> 16)
            == expected_mode
        )
        assert archive.read(name="start.sh") == b"#!/bin/sh\nexit 0\n"
