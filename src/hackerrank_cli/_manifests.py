"""Add repository manifest publishing commands."""

import os
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING

import click
from hackerrank.client import HackerRank
from hackerrank.exceptions import HackerRankError
from hackerrank.transports import Transport

if TYPE_CHECKING:
    import hackerrank_manifests.repository


def _load_repository(  # noqa: NTR001
    *, root: Path, find_library: Callable[[str], ModuleSpec | None]
) -> "hackerrank_manifests.repository.Repository":
    """Load the manifest library only when invoking a manifest command."""
    if find_library("hackerrank_manifests") is None:
        message = (
            "Install hackerrank-manifests in the same environment. "
            "See https://github.com/adamtheturtle/hackerrank-manifests/releases."
        )
        raise click.ClickException(message=message)
    # Load the optional dependency only for the manifest commands.
    import hackerrank_manifests.repository  # noqa: PLC0415  # pylint: disable=C0415

    try:
        return hackerrank_manifests.repository.Repository.load(root=root)
    except (OSError, ValueError) as error:
        raise click.ClickException(message=str(object=error)) from error


def create_manifests_cli(
    *,
    transport: Transport | None,
    find_library: Callable[[str], ModuleSpec | None] = find_spec,
) -> click.Group:
    """Create the commands for publishing versioned YAML declarations."""

    @click.group()
    def manifests() -> None:
        """Validate and publish a repository of YAML declarations."""

    @click.command()
    @click.argument(
        "root",
        required=False,
        default=".",
        type=click.Path(path_type=Path, file_okay=False, exists=True),
    )
    def validate(root: Path) -> None:
        """Validate manifests and their local files offline."""
        repository = _load_repository(root=root, find_library=find_library)
        click.echo(
            message=f"Validated {len(repository.questions)} questions and "
            f"{len(repository.templates)} templates."
        )

    @click.command()
    @click.argument(
        "root",
        required=False,
        default=".",
        type=click.Path(path_type=Path, file_okay=False, exists=True),
    )
    @click.option(
        "--create-missing",
        is_flag=True,
        help="Create missing records and write their IDs to YAML.",
    )
    def sync(root: Path, *, create_missing: bool) -> None:
        """Publish questions followed by their interview templates."""
        repository = _load_repository(root=root, find_library=find_library)
        token = os.environ.get(key="HACKERRANK_API_TOKEN", default="").strip()
        if token == "":
            message = "Set HACKERRANK_API_TOKEN to publish."
            raise click.ClickException(message=message)
        try:
            with HackerRank(
                api_key=token, retries=3, transport=transport
            ) as client:
                repository.publish(
                    client=client,
                    create_missing=create_missing,
                    log=click.echo,
                )
        except HackerRankError as error:
            message = f"HackerRank request failed (HTTP {error.status_code})."
            raise click.ClickException(message=message) from error
        except (OSError, ValueError) as error:
            raise click.ClickException(message=str(object=error)) from error

    manifests.add_command(cmd=validate)
    manifests.add_command(cmd=sync)
    return manifests
