"""Figure 14. Run one variant using the two-case Deployment command and its defaults."""
from typing import Annotated

import typer

from Deployment.Online_Diagnosis.lars.cli import app as deployment
from Deployment.Online_Diagnosis.lars.paper_pipeline import ABLATIONS

# Keep the model, inputs, retrieval settings and evidence budget identical across runs.
FIGURE_14 = {
    "full": "LARS",
    "no-lfhi": "(a) w/o LFHI",
    "no-cross": "(b) w/o Cross-layer",
    "no-known": "(c) w/o Known",
    "no-hiom": "(d) w/o HIOM-DB",
    "no-codegraph": "(e) w/o CodeGraph DB",
}

app = typer.Typer(add_completion=False)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def run(ctx: typer.Context, variant: Annotated[str, typer.Argument(help=", ".join(FIGURE_14))]):
    """Run VARIANT followed by Deployment paper options. The default is offline check."""
    if variant not in FIGURE_14 or variant not in ABLATIONS:
        raise typer.BadParameter("Choose one of " + ", ".join(FIGURE_14))
    if any(arg.split("=", 1)[0] == "--ablation" for arg in ctx.args):
        raise typer.BadParameter("Specify the variant only once")
    typer.echo(FIGURE_14[variant])
    deployment(args=["paper", "--ablation", variant, *ctx.args], standalone_mode=False)


if __name__ == "__main__":
    app()
