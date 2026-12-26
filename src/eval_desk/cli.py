import asyncio
import logging
from pathlib import Path
from typing import Annotated

import typer
import yaml
from rich.console import Console

from .evaluators.registry import list_scenarios as scenarios
from .report import markdown
from .runner.engine import EvalRunner
from .storage.db import Store

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)
console = Console(markup=False, highlight=False)


@app.command()
def list_scenarios() -> None:
    for name in scenarios():
        console.print(name)


@app.command()
def run_ab(
    scenario: Annotated[str, typer.Option()],
    prompt_a: Annotated[Path, typer.Option()],
    prompt_b: Annotated[Path, typer.Option()],
    dataset: Annotated[Path, typer.Option()],
    mock: bool = False,
    judge: bool = False,
    concurrency: int = typer.Option(6, min=1, max=100),
) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    store = Store()
    try:
        rid = asyncio.run(
            EvalRunner(store, concurrency).run_ab(
                scenario, prompt_a, prompt_b, dataset, mock, judge
            )
        )
    except (ValueError, OSError, yaml.YAMLError, NotImplementedError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    run, rows = store.read(rid)
    console.print(f"Run ID = {rid}")
    console.print(markdown(run, rows))
    if any("request_error" in r["bad_case_tags"] for r in rows):
        raise typer.Exit(1)


@app.command()
def export_report(
    run_id: Annotated[int, typer.Option()], output: Path | None = None
) -> None:
    try:
        report = markdown(*Store().read(run_id))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    path = output or Path(f"reports/run_{run_id}.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report, encoding="utf-8")
    console.print(str(path.resolve()))


if __name__ == "__main__":
    app()
