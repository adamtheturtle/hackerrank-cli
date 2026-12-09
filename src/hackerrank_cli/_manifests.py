"""Expose the standalone manifest publisher inside the HackerRank CLI."""

import click
from hackerrank_manifests.cli import main as publish_manifests


@click.command(
    add_help_option=False,
    context_settings={"ignore_unknown_options": True},
)
@click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
def manifests(*, arguments: tuple[str, ...]) -> None:
    """Validate and publish a repository of YAML declarations."""
    publish_manifests(argv=arguments if bool(arguments) else ("--help",))
