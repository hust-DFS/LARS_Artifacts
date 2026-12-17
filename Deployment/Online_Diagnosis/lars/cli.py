"""LARS Figure 7 command line."""
import typer

from .paper_cli import paper

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main():
    """LARS storage incident diagnosis for the two supplied cases."""


app.command("paper")(paper)
