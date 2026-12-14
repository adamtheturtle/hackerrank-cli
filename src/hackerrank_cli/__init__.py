"""Upload project starter code using the released HackerRank SDK."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import click
import httpx
import httpx2
from hackerrank.client import HackerRank
from hackerrank.exceptions import HackerRankError
from hackerrank.project_configuration import configure_project_archive
from hackerrank.projects import build_project_archive
from hackerrank.question_validation import (
    DEFAULT_SYSTEM_PROMPT_MAX_CHARS,
    validate_custom_system_prompt,
)
from hackerrank.transports import Transport
from hackerrank.types import QuestionChanges

from hackerrank_cli._api import create_api_cli
from hackerrank_cli._manifests import manifests
from hackerrank_cli._sources import (
    PreparedSource,
    prepare_source,
    require_regular_file,
    validate_path,
)


def create_cli(*, transport: Transport | None = None) -> click.Group:
    """Create the CLI, optionally using a supported SDK transport."""

    @click.group(name="hackerrank")
    @click.version_option(
        version=version(distribution_name="hackerrank-cli"),
        prog_name="hackerrank",
    )
    def cli() -> None:
        """Manage HackerRank uploads, prompts and the complete API."""

    @cli.group()
    def questions() -> None:
        """Manage project-question starter files and AI prompts."""

    @click.argument("question_id")
    @click.option(
        "--directory",
        type=click.Path(path_type=Path, readable=False),
        help="Project directory.",
    )
    @click.option(
        "--file",
        "source_file",
        type=click.Path(path_type=Path, readable=False),
        help="One starter file, uploaded as a single-file project archive.",
    )
    @click.option(
        "--configuration-file",
        type=click.Path(path_type=Path, exists=True, dir_okay=False),
        help=(
            "Native project configuration to add or replace "
            "at the archive root."
        ),
    )
    @click.option(
        "--exclude",
        multiple=True,
        help="Additional Gitignore pattern at the upload root. Repeatable.",
    )
    @click.option(
        "--include",
        type=click.Path(path_type=Path, readable=False),
        multiple=True,
        help="Exact project-relative file path. Repeatable.",
    )
    @click.option(
        "--dry-run",
        is_flag=True,
        help="Validate and list files without credentials or network access.",
    )
    @click.option(
        "--retries",
        type=click.IntRange(min=0),
        default=0,
        show_default=True,
        help="Retry count delegated to the SDK for this repeatable upload.",
    )
    def upload(  # noqa: PLR0913 - Click command options.
        *,
        question_id: str,
        directory: Path | None,
        source_file: Path | None,
        exclude: tuple[str, ...],
        retries: int,
        configuration_file: Path | None,
        dry_run: bool,
        include: tuple[Path, ...],
    ) -> None:
        """Replace project starter files while preserving question
        metadata.
        """
        _upload(
            question_id=question_id,
            directory=directory,
            source_file=source_file,
            configuration_file=configuration_file,
            exclude=exclude,
            retries=retries,
            dry_run=dry_run,
            transport=transport,
            include=include,
        )

    @click.option(
        "--directory",
        type=click.Path(path_type=Path, readable=False),
        help="Project directory.",
    )
    @click.option(
        "--file",
        "source_file",
        type=click.Path(path_type=Path, readable=False),
        help="One starter file, packaged as a single-file project archive.",
    )
    @click.option(
        "--configuration-file",
        type=click.Path(path_type=Path, exists=True, dir_okay=False),
        help=(
            "Native project configuration to add or replace "
            "at the archive root."
        ),
    )
    @click.option(
        "--exclude",
        multiple=True,
        help="Additional Gitignore pattern at the upload root. Repeatable.",
    )
    @click.option(
        "--include",
        type=click.Path(path_type=Path, readable=False),
        multiple=True,
        help="Exact project-relative file path. Repeatable.",
    )
    @click.option(
        "--output",
        type=click.Path(dir_okay=False, allow_dash=True),
        required=True,
        help=(
            "New ZIP file, or - for binary standard output. "
            "Never overwrites files."
        ),
    )
    def archive(  # noqa: PLR0913 - Click command options.
        *,
        directory: Path | None,
        source_file: Path | None,
        configuration_file: Path | None,
        exclude: tuple[str, ...],
        output: str,
        include: tuple[Path, ...],
    ) -> None:
        """Export a project ZIP without credentials or network access."""
        _validate_source(
            directory=directory,
            source_file=source_file,
            exclude=exclude,
            include=include,
        )
        with (
            _preparation_errors(),
            prepare_source(
                directory=directory,
                file=source_file,
                excludes=exclude,
                includes=include,
            ) as source,
        ):
            contents = _project_zip(
                source=source,
                configuration=_read_configuration(file=configuration_file),
            )
            with click.open_file(filename=output, mode="xb") as destination:
                _ = destination.write(contents)

    @click.argument("question_id")
    @click.option(
        "--prompt-file",
        type=click.Path(
            path_type=Path, exists=True, dir_okay=False, readable=True
        ),
        required=True,
        help=("UTF-8 system prompt. An empty file clears it."),
    )
    @click.option(
        "--system-prompt-max-chars",
        type=click.IntRange(min=1),
        default=DEFAULT_SYSTEM_PROMPT_MAX_CHARS,
        show_default=True,
        help="Maximum system prompt length in characters.",
    )
    @click.option(
        "--dry-run",
        is_flag=True,
        help="Validate the prompt without credentials or network access.",
    )
    def set_system_prompt(
        *,
        question_id: str,
        prompt_file: Path,
        system_prompt_max_chars: int,
        dry_run: bool,
    ) -> None:
        """Set the AI system prompt on an existing project question."""
        _set_system_prompt(
            question_id=question_id,
            prompt_file=prompt_file,
            system_prompt_max_chars=system_prompt_max_chars,
            dry_run=dry_run,
            transport=transport,
        )

    _ = questions.command()(set_system_prompt)
    _ = questions.command()(archive)
    _ = questions.command()(upload)
    cli.add_command(cmd=create_api_cli(transport=transport))
    cli.add_command(cmd=manifests)
    return cli


def _read_system_prompt(
    *, prompt_file: Path, system_prompt_max_chars: int
) -> str:
    """Read the UTF-8 prompt and validate its character count locally."""
    try:
        prompt = prompt_file.read_bytes().decode(encoding="utf-8")
    except (OSError, UnicodeError):
        msg = "Could not read --prompt-file as UTF-8."
        raise click.ClickException(message=msg) from None
    try:
        validate_custom_system_prompt(
            question_type=None,
            custom_system_prompt=prompt,
            system_prompt_max_chars=system_prompt_max_chars,
        )
    except ValueError as error:
        raise click.BadParameter(
            message=str(object=error), param_hint="--prompt-file"
        ) from None
    return prompt


def _set_system_prompt(
    *,
    question_id: str,
    prompt_file: Path,
    system_prompt_max_chars: int,
    dry_run: bool,
    transport: Transport | None,
) -> None:
    """Validate exact prompt bytes and preserve question metadata."""
    if (
        not question_id.isascii()
        or not question_id.isdecimal()
        or int(question_id) < 1
    ):
        msg = "QUESTION_ID must be a positive decimal integer."
        raise click.BadParameter(message=msg, param_hint="QUESTION_ID")
    prompt = _read_system_prompt(
        prompt_file=prompt_file,
        system_prompt_max_chars=system_prompt_max_chars,
    )
    if dry_run:
        click.echo(
            message=(
                "Would set system prompt for HackerRank project "
                f"question {question_id}"
            )
        )
        return
    api_key = _api_key()
    try:
        with HackerRank(
            api_key=api_key,
            transport=transport,
            system_prompt_max_chars=system_prompt_max_chars,
        ) as client:
            _write_system_prompt(
                client=client, question_id=question_id, prompt=prompt
            )
    except HackerRankError as error:
        msg = (
            "HackerRank rejected the prompt update "
            f"(HTTP {error.status_code})."
        )
        raise click.ClickException(message=msg) from None
    except (httpx.TransportError, httpx2.TransportError):
        msg = "Could not reach HackerRank. Check your network connection."
        raise click.ClickException(message=msg) from None
    except (ValueError, TypeError):
        msg = (
            "HackerRank returned an invalid response. "
            "Check the question before trying again."
        )
        raise click.ClickException(message=msg) from None
    click.echo(
        message=(
            f"Set system prompt for HackerRank project question {question_id}"
        )
    )


def _write_system_prompt(
    *, client: HackerRank, question_id: str, prompt: str
) -> None:
    """Read existing metadata before replacing a project's system
    prompt.
    """
    current = client.questions.get(question_id=question_id)
    if not current.supports_custom_system_prompt:
        msg = "System prompts are supported for project (fullstack) questions."
        raise click.ClickException(message=msg)
    _ = client.questions.update_metadata(
        question_id=question_id,
        changes=QuestionChanges(custom_system_prompt=prompt),
    )


def _validate_source(
    *,
    directory: Path | None,
    source_file: Path | None,
    exclude: tuple[str, ...],
    include: tuple[Path, ...],
) -> None:
    """Validate the shared archive and upload source options."""
    if (directory is None) == (source_file is None):
        msg = "Provide exactly one of --directory or --file."
        raise click.UsageError(message=msg)
    if len(exclude) > 0 and directory is None:
        msg = "--exclude requires --directory."
        raise click.UsageError(message=msg)
    if len(include) > 0 and directory is None:
        msg = "--include requires --directory."
        raise click.UsageError(message=msg)
    if len(include) > 0 and len(exclude) > 0:
        msg = "--include and --exclude cannot be used together."
        raise click.UsageError(message=msg)


def _api_key() -> str:
    """Read a nonempty API token without printing its value."""
    api_key = os.environ.get(key="HACKERRANK_API_TOKEN")
    if api_key is None or api_key.strip() == "":
        msg = (
            "HACKERRANK_API_TOKEN is missing or empty. "
            "Set it in the environment."
        )
        raise click.ClickException(message=msg)
    return api_key


def _read_configuration(*, file: Path | None) -> bytes | None:
    """Read an optional native configuration before any network call."""
    if file is None:
        return None
    validate_path(path=file.absolute())
    require_regular_file(path=file)
    return file.read_bytes()


def _project_zip(
    *, source: PreparedSource, configuration: bytes | None
) -> bytes:
    """Package prepared starter files for the released SDK's ZIP API."""
    if source.directory is None:
        with BytesIO() as buffer:
            with ZipFile(
                file=buffer, mode="w", compression=ZIP_DEFLATED
            ) as archive:
                info = ZipInfo(filename=Path(source.files[0]).name)
                info.external_attr = source.file_mode << 16
                archive.writestr(
                    zinfo_or_arcname=info,
                    data=source.contents,
                    compress_type=ZIP_DEFLATED,
                )
            contents = buffer.getvalue()
    else:
        contents = build_project_archive(
            directory=source.directory,
            files=[Path(name) for name in source.files],
        )
    if configuration is None:
        return contents
    return configure_project_archive(
        archive=contents, configuration=configuration
    )


def _send_upload(
    *,
    question_id: str,
    archive: bytes,
    retries: int,
    transport: Transport | None,
) -> None:
    """Delegate communication and retries to the SDK; report safe
    errors.
    """
    api_key = _api_key()
    try:
        with HackerRank(
            api_key=api_key, transport=transport, retries=retries
        ) as client:
            _ = client.questions.upload_project_zip(
                question_id=question_id, file=archive
            )
    except HackerRankError as error:
        # Response bodies can contain secrets; only report the status.
        msg = f"HackerRank rejected the upload (HTTP {error.status_code})."
        raise click.ClickException(message=msg) from None
    except (httpx.TransportError, httpx2.TransportError):
        msg = "Could not reach HackerRank. Check your network connection."
        raise click.ClickException(message=msg) from None
    except (ValueError, TypeError):
        msg = (
            "HackerRank returned an invalid response. The upload may have "
            "succeeded; check the question before trying again."
        )
        raise click.ClickException(message=msg) from None


def _upload(  # noqa: PLR0913 - Click options plus the SDK transport boundary.
    *,
    question_id: str,
    directory: Path | None,
    source_file: Path | None,
    configuration_file: Path | None,
    exclude: tuple[str, ...],
    retries: int,
    dry_run: bool,
    transport: Transport | None,
    include: tuple[Path, ...],
) -> None:
    """Prepare every byte before credentials or a network mutation."""
    _validate_source(
        directory=directory,
        source_file=source_file,
        exclude=exclude,
        include=include,
    )
    if (
        not question_id.isascii()
        or not question_id.isdecimal()
        or int(question_id) < 1
    ):
        msg = "QUESTION_ID must be a positive decimal integer."
        raise click.BadParameter(message=msg, param_hint="QUESTION_ID")
    with (
        _preparation_errors(),
        prepare_source(
            directory=directory,
            file=source_file,
            excludes=exclude,
            includes=include,
        ) as source,
    ):
        archive = _project_zip(
            source=source,
            configuration=_read_configuration(file=configuration_file),
        )
        target = f"HackerRank project question {question_id}"
        if dry_run:
            click.echo(message=f"Would update {target}")
            for name in source.files:
                click.echo(message=f"  {name}")
            if (
                configuration_file is not None
                and "hackerrank.yml" not in source.files
            ):
                click.echo(message="  hackerrank.yml")
            return
        _send_upload(
            question_id=question_id,
            archive=archive,
            retries=retries,
            transport=transport,
        )
        click.echo(message=f"Updated {target}")


@contextmanager
def _preparation_errors() -> Generator[None]:
    """Report source and archive errors consistently for both commands."""
    try:
        yield
    except UnicodeError:
        msg = ".gitignore files must be valid UTF-8."
        raise click.ClickException(message=msg) from None
    except OSError as error:
        msg = f"Could not prepare upload files ({type(error).__name__})."
        raise click.ClickException(message=msg) from None
    except ValueError as error:
        raise click.ClickException(message=str(object=error)) from None


main: click.Group = create_cli()
