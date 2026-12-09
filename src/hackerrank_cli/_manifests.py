"""Expose the standalone manifest publisher inside the HackerRank CLI."""

import click

try:
    from hackerrank_manifests import cli as _publisher
except ModuleNotFoundError as error:
    if error.name != "hackerrank_manifests":
        raise

    def _publish(*, argv: tuple[str, ...]) -> None:
        """Report that the manifest publisher needs to be installed."""
        del argv
        message = (
            "Install hackerrank-manifests in the same environment. "
            "See https://github.com/adamtheturtle/hackerrank-manifests/releases."
        )
        raise click.ClickException(message=message)

else:

    def _publish(*, argv: tuple[str, ...]) -> None:
        """Run the installed manifest publisher."""
        _publisher.main(argv=argv)


@click.command(
    add_help_option=False,
    context_settings={"ignore_unknown_options": True},
)
@click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
def manifests(*, arguments: tuple[str, ...]) -> None:
    """Validate and publish a repository of YAML declarations."""
    _publish(argv=arguments if bool(arguments) else ("--help",))
