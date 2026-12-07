"""Expose the standalone manifest publisher inside the HackerRank CLI."""

from importlib.util import find_spec

import click


@click.command(
    add_help_option=False,
    context_settings={"ignore_unknown_options": True},
)
@click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
def manifests(*, arguments: tuple[str, ...]) -> None:
    """Validate and publish a repository of YAML declarations."""
    if find_spec(name="hackerrank_manifests") is None:
        message = (
            "Install hackerrank-manifests in the same environment. "
            "See https://github.com/adamtheturtle/hackerrank-manifests/releases."
        )
        raise click.ClickException(message=message)

    # Load the optional command only when the user invokes it.
    from hackerrank_manifests.cli import (  # noqa: PLC0415  # pylint: disable=C0415
        main as publisher,
    )

    publisher(argv=arguments if bool(arguments) else ("--help",))
