"""`triage logs` (one query from flags) and `triage chat` (ask in plain words)."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console

from triage.diagnosis.gap import describe, load_catalog
from triage.diagnosis.page import render_page, write_page
from triage.logs import LogQuery, UnknownServiceError, compile_query
from triage.logs.client import LogSourceError, SessionExpiredError
from triage.logs.compile import iso
from triage.logs.digest import format_digest, format_problem, problems
from triage.logs.render import LogView, format_text
from triage.logs.runner import LogSearch
from triage.logs.timeline import find_timelines, format_timelines

console = Console()

_UNITS = {"m": 1, "h": 60, "d": 1440}


def parse_last(value: str) -> int:
    """Turn "15m", "2h", "1d" or "90" into minutes.

    @param value - Duration text
    @returns Minutes
    @raises typer.BadParameter - Not a duration
    """
    m = re.fullmatch(r"\s*(\d+)\s*([mhd]?)\s*", value.lower())
    if not m:
        raise typer.BadParameter(f"{value!r} is not a duration like 15m, 2h or 1d")
    return int(m.group(1)) * _UNITS[m.group(2) or "m"]


def _print(text: str) -> None:
    console.print(text, markup=False, highlight=False, soft_wrap=True)


def _run(search: LogSearch, q: LogQuery) -> LogView | None:
    try:
        return search.run(q)
    except SessionExpiredError as exc:
        console.print(f"[red]session:[/] {exc}", highlight=False)
    except UnknownServiceError as exc:
        console.print(f"[yellow]{exc}[/]", highlight=False)
    except LogSourceError as exc:
        console.print(f"[red]log cluster:[/] {exc}", highlight=False)
    return None


def logs_cmd(
    service: Annotated[
        list[str] | None,
        typer.Option("--service", "-s", help="Service or alias; repeatable"),
    ] = None,
    env: Annotated[str, typer.Option("--env", "-e")] = "preprod",
    last: Annotated[str, typer.Option("--last", help="Window ending now: 15m, 2h, 1d")] = "15m",
    start: Annotated[datetime | None, typer.Option(help="Absolute start, UTC")] = None,
    end: Annotated[datetime | None, typer.Option(help="Absolute end, UTC")] = None,
    correlation_id: Annotated[str | None, typer.Option("--corr", "-c")] = None,
    user_id: Annotated[str | None, typer.Option("--user")] = None,
    org_id: Annotated[str | None, typer.Option("--org")] = None,
    operation: Annotated[str | None, typer.Option("--operation", "-o")] = None,
    level: Annotated[str | None, typer.Option("--level", "-l", help="error, warn, info, debug")] = (
        None
    ),
    text: Annotated[str | None, typer.Option("--text", "-t", help="Phrase in the message")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n")] = 100,
    oldest_first: Annotated[bool, typer.Option("--oldest-first")] = False,
    show_query: Annotated[
        bool,
        typer.Option("--show-query", help="Print the compiled query; send nothing"),
    ] = False,
    raw: Annotated[
        bool,
        typer.Option("--raw", help="Every line per service instead of the digest"),
    ] = False,
) -> None:
    """Search the live logs (read-only) with explicit filters."""
    try:
        # model_validate, not the constructor: `level` arrives as plain text and
        # LogQuery is what checks it against the allowed severities.
        q = LogQuery.model_validate(
            {
                "env": env,
                "services": service or [],
                "last_minutes": parse_last(last),
                "start": start,
                "end": end,
                "correlation_id": correlation_id,
                "user_id": user_id,
                "org_id": org_id,
                "operation": operation,
                "level": level,
                "text": text,
                "limit": limit,
                "newest_first": not oldest_first,
            },
        )
    except ValidationError as exc:
        console.print(f"[red]invalid query:[/] {exc}", highlight=False)
        raise typer.Exit(2) from None
    search = LogSearch()
    if show_query:
        try:
            compiled = compile_query(q, search.smap, now=datetime.now(UTC))
        except UnknownServiceError as exc:
            console.print(f"[yellow]{exc}[/]", highlight=False)
            raise typer.Exit(2) from None
        console.print_json(json.dumps({"indices": compiled.indices, "body": compiled.body}))
        return
    view = _run(search, q)
    if view is None:
        raise typer.Exit(1)
    _print(format_text(view) if raw else format_digest(view, hint="--raw shows every line."))


def timeline_cmd(
    correlation_id: Annotated[str | None, typer.Option("--corr", "-c")] = None,
    trace_id: Annotated[str | None, typer.Option("--trace")] = None,
    text: Annotated[
        str | None,
        typer.Option("--text", "-t", help="Phrase the event must hold, e.g. a trigger code"),
    ] = None,
    env: Annotated[str, typer.Option("--env", "-e")] = "preprod",
    last: Annotated[str, typer.Option("--last", help="Window ending now: 2h, 1d, 7d")] = "1d",
    start: Annotated[datetime | None, typer.Option(help="Absolute start, UTC")] = None,
    end: Annotated[datetime | None, typer.Option(help="Absolute end, UTC")] = None,
    html: Annotated[
        bool,
        typer.Option("--html", help="Also write the Timeline page and open it in the browser"),
    ] = False,
) -> None:
    """One event's Timeline across services, from a correlation id or a trace_id (read-only)."""
    if not (correlation_id or trace_id):
        console.print("[red]give --corr or --trace[/]", highlight=False)
        raise typer.Exit(2)
    try:
        window = LogQuery.model_validate(
            {"env": env, "last_minutes": parse_last(last), "start": start, "end": end},
        )
        timelines = find_timelines(
            LogSearch(),
            correlation_id=correlation_id,
            trace_id=trace_id,
            text=text,
            env=env,
            last_minutes=window.last_minutes,
            start=start,
            end=end,
        )
    except ValidationError as exc:
        console.print(f"[red]invalid window:[/] {exc}", highlight=False)
        raise typer.Exit(2) from None
    except SessionExpiredError as exc:
        console.print(f"[red]session:[/] {exc}", highlight=False)
        raise typer.Exit(1) from None
    except UnknownServiceError as exc:
        console.print(f"[yellow]{exc}[/]", highlight=False)
        raise typer.Exit(1) from None
    except LogSourceError as exc:
        console.print(f"[red]log cluster:[/] {exc}", highlight=False)
        raise typer.Exit(1) from None
    since, until = window.window(datetime.now(UTC))
    catalog = load_catalog()
    _print(
        format_timelines(
            timelines,
            asked=correlation_id or "",
            window=(iso(since), iso(until)),
            diagnose=lambda t: describe(t, catalog),
        ),
    )
    if html and timelines:
        page = render_page(
            timelines,
            catalog,
            asked=correlation_id or "",
            window=(iso(since), iso(until)),
        )
        path = write_page(page, correlation_id or trace_id or "")
        console.print(f"\nPage: {path.as_uri()}", highlight=False)
        typer.launch(str(path))


_HELP = """Ask for logs in plain words, e.g.
  errors in the resolver in preprod in the last hour
  notification logs for correlation id 3f2a…   then: only errors · now the emailer · explain
After an answer: show N (one problem in full) · explain N (ask the model about one problem)
Commands: /raw (every line)  /query (the current LogQuery)  /link  /help  /quit"""
_CHAT_HINT = "Next: show 1 · explain 1 · /raw (every line) · /link"
_PROBLEM_COMMAND = re.compile(r"/?(show|explain)\s+(\d+)", re.IGNORECASE)


async def _chat() -> None:
    from triage.core.config import Settings
    from triage.core.providers import build_llm
    from triage.logs.chat import ChatError, ExplainTurn, ReplyTurn, explain, plan_turn

    settings = Settings.load()
    llm = build_llm(settings)
    search = LogSearch()
    previous: LogQuery | None = None
    last_view: LogView | None = None
    console.print(f"[bold]triage chat[/] · {settings.llm.provider}/{settings.llm.resolved_model()}")
    console.print(_HELP, highlight=False)
    async with llm:
        while True:
            try:
                question = (await asyncio.to_thread(console.input, "\n[bold cyan]you>[/] ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not question:
                continue
            if question in ("/quit", "/exit", "/q"):
                break
            if question == "/help":
                console.print(_HELP, highlight=False)
                continue
            if question == "/query":
                console.print_json(previous.model_dump_json() if previous else "null")
                continue
            if question == "/link":
                console.print(last_view.link if last_view else "no results yet", highlight=False)
                continue
            if question == "/raw":
                _print(format_text(last_view) if last_view else "no results yet")
                continue
            command = _PROBLEM_COMMAND.fullmatch(question)
            if command:
                found = problems(last_view) if last_view else []
                number = int(command.group(2))
                if not 1 <= number <= len(found):
                    console.print(f"No problem {number}: the last answer has {len(found)}.")
                elif command.group(1).lower() == "show":
                    _print(format_problem(found[number - 1], number))
                else:
                    assert last_view is not None
                    with console.status("reading the lines…"):
                        answer = await explain(question, last_view, llm, problem=found[number - 1])
                    console.print(answer, highlight=False)
                continue
            try:
                turn = await plan_turn(question, previous, llm, search.smap, now=datetime.now(UTC))
            except ChatError as exc:
                console.print(f"[yellow]{exc}[/]", highlight=False)
                continue
            if isinstance(turn, ReplyTurn):
                console.print(turn.text, highlight=False)
                continue
            if isinstance(turn, ExplainTurn):
                if last_view is None or not last_view.shown:
                    console.print("Nothing to explain yet: ask for some logs first.")
                    continue
                with console.status("reading the lines…"):
                    answer = await explain(question, last_view, llm)
                console.print(answer, highlight=False)
                continue
            console.print(
                f"[dim]→ {turn.query.model_dump_json(exclude_defaults=True)}[/]",
                highlight=False,
            )
            with console.status("searching…"):
                view = await asyncio.to_thread(_run, search, turn.query)
            if view is not None:
                previous, last_view = turn.query, view
                _print(format_digest(view, hint=_CHAT_HINT))


def chat_cmd() -> None:
    """Chat window: ask for logs in plain words (uses the configured LLM)."""
    asyncio.run(_chat())
