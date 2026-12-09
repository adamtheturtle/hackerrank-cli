"""Expose the standalone manifest publisher inside the HackerRank CLI."""

from collections.abc import Callable
from importlib.machinery import ModuleSpec
from importlib.util import find_spec

import click


def create_manifests_cli(
    *, find_library: Callable[[str], ModuleSpec | None]
) -> click.Command:
    """Build the command that delegates to the optional publisher."""

    @click.command(
        name="manifests",
        add_help_option=False,
        context_settings={"ignore_unknown_options": True},
    )
    @click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
    def run_manifests(*, arguments: tuple[str, ...]) -> None:
        """Validate and publish a repository of YAML declarations."""
        if find_library("hackerrank_manifests") is None:
            message = (
                "Install hackerrank-manifests in the same environment. "
                "See https://github.com/adamtheturtle/hackerrank-manifests/releases."
            )
            raise click.ClickException(message=message)

        # Load the optional command only when the user invokes it.
        # pylint: disable-next=import-outside-toplevel
        from hackerrank_manifests.cli import (  # noqa: PLC0415
            main as publisher,
        )

        publisher(argv=arguments if bool(arguments) else ("--help",))

    return run_manifests


manifests: click.Command = create_manifests_cli(find_library=find_spec)
