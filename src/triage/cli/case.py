"""`triage case run` and `triage case resume`: triage one Case through the graph."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console

from triage.cases.bundle import CASES_DIR, CaseBundle, bundle_search
from triage.cases.reports import ReportStore
from triage.cases.run import Case, RunResult, TriageRun, UnknownRunError
from triage.core.config import Settings
from triage.core.providers import build_llm
from triage.diagnosis.gap import load_catalog
from triage.logs.client import LogSourceError

case_app = typer.Typer(no_args_is_help=True, help="Triage one Case: graph, approval, Report.")
console = Console()


def _show(result: RunResult) -> None:
    if result.draft and result.status == "awaiting_approval":
        console.print(result.draft, markup=False, highlight=False, soft_wrap=True)
    console.print(f"\nrun {result.run_id}: {result.status} · tokens {result.tokens}"
                  + (f" · {result.stop}" if result.stop else "")
                  + (f" · report {result.report_id}" if result.report_id else ""),
                  highlight=False)


async def _run(case: Case, replay: bool) -> RunResult:
    bundle = CaseBundle(CASES_DIR / case.case_id)
    search = bundle_search(bundle, replay=replay)
    if not replay:
        bundle.save_case(case.model_dump_json(indent=1))
    store = ReportStore()
    catalog = load_catalog()
    if catalog is not None and (warning := catalog.staleness_warning()):
        console.print(f"[yellow]{warning}[/]", highlight=False)
    llm = build_llm(Settings.load())
    async with llm:
        runner = TriageRun(search, catalog, llm, store, bundle=bundle, replay=replay)
        result = await runner.start(case)
        _show(result)
        if result.status != "awaiting_approval":
            return result
        answer = await asyncio.to_thread(
            console.input, "\nApprove and store this Report? (y)es / (n)o / (l)ater: ",
        )
        choice = answer.strip().lower()[:1]
        if choice not in ("y", "n"):
            console.print(f"Paused. Later: triage case resume {result.run_id} --approve "
                          "(or --reject)", highlight=False)
            return result
        result = await runner.resume(result.run_id, approved=choice == "y")
    _show(result)
    return result


@case_app.command("run")
def run_cmd(
    case_id: Annotated[str, typer.Option("--id", help="A name for the Case, e.g. ACC-1234")],
    complaint: Annotated[
        str, typer.Option("--complaint", "-q", help="The complaint, in plain words"),
    ] = "",
    correlation_id: Annotated[str | None, typer.Option("--corr", "-c")] = None,
    trace_id: Annotated[str | None, typer.Option("--trace")] = None,
    text: Annotated[str | None, typer.Option("--text", "-t", help="Trigger code or phrase")] = None,
    env: Annotated[str, typer.Option("--env", "-e")] = "preprod",
    start: Annotated[datetime | None, typer.Option(help="Window start, UTC")] = None,
    end: Annotated[datetime | None, typer.Option(help="Window end, UTC")] = None,
    replay: Annotated[
        bool, typer.Option("--replay", help="Replay the Case bundle; no cluster call"),
    ] = False,
) -> None:
    """Triage one Case: Timeline, Gap, contracts, Hypotheses, checks; pause for approval."""
    try:
        if replay:
            saved = CaseBundle(CASES_DIR / case_id).load_case()
            if saved is None:
                console.print(f"[red]no Case bundle for {case_id}[/] in {CASES_DIR}",
                              highlight=False)
                raise typer.Exit(2)
            case = Case.model_validate_json(saved)
        else:
            if not complaint:
                console.print("[red]give --complaint[/]", highlight=False)
                raise typer.Exit(2)
            case = Case(case_id=case_id, complaint=complaint, correlation_id=correlation_id,
                        trace_id=trace_id, text=text, env=env, start=start, end=end)
    except ValidationError as exc:
        console.print(f"[red]invalid Case:[/] {exc}", highlight=False)
        raise typer.Exit(2) from None
    try:
        asyncio.run(_run(case, replay))
    except LogSourceError as exc:
        console.print(f"[red]log cluster:[/] {exc}", highlight=False)
        raise typer.Exit(1) from None


@case_app.command("resume")
def resume_cmd(
    run_id: str,
    approve: Annotated[bool, typer.Option("--approve/--reject", help="The decision")],
) -> None:
    """Approve (store the Report) or reject a paused run."""
    runner = TriageRun(None, None, None, ReportStore())
    try:
        _show(asyncio.run(runner.resume(run_id, approved=approve)))
    except UnknownRunError as exc:
        console.print(f"[red]{exc}[/]", highlight=False)
        raise typer.Exit(2) from None
