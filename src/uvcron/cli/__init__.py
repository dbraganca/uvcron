import typer

from uvcron.cli import tasks

app = typer.Typer(
    help="Schedule plain Python scripts, with no LLM in the loop.", no_args_is_help=True
)
app.command("init")(tasks.init)
app.command("check")(tasks.check)
app.command("run")(tasks.run)
app.command("deploy")(tasks.deploy)
app.command("trigger")(tasks.trigger)
app.command("status")(tasks.status)
app.command("logs")(tasks.logs)

secrets = typer.Typer(
    help="Secrets, kept in the macOS keychain; deploy uploads them to GitHub.", no_args_is_help=True
)
secrets.command("set")(tasks.secrets_set)
app.add_typer(secrets, name="secrets")


@app.callback()
def _main() -> None:
    """Schedule plain Python scripts, with no LLM in the loop."""


__all__ = ["app"]
