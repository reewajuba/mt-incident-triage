"""`triage` command line."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from triage import __version__
from triage.catalog import Catalog, Workspace, build_catalog
from triage.catalog.build import default_catalog_path
from triage.cli.case import case_app
from triage.cli.logs import chat_cmd, logs_cmd, timeline_cmd
from triage.core.logging import setup_logging

app = typer.Typer(no_args_is_help=True, add_completion=False)
catalog_app = typer.Typer(no_args_is_help=True, help="The operation catalog (tier-2 lookup).")
app.add_typer(catalog_app, name="catalog")
app.add_typer(case_app, name="case")
app.command("logs")(logs_cmd)
app.command("chat")(chat_cmd)
app.command("timeline")(timeline_cmd)
console = Console()

WorkspaceOpt = Annotated[
    Path, typer.Option("--workspace", "-w", help="Path to workspace.yaml", exists=True)
]
CatalogOpt = Annotated[Path, typer.Option("--catalog", "-c", help="Path to catalog.json")]


def _version(value: bool) -> None:
    if value:
        console.print(f"triage {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True)
    ] = False,
) -> None:
    """Cross-service incident triage."""
    setup_logging()


@catalog_app.command("build")
def catalog_build(
    workspace: WorkspaceOpt = Path("workspace.yaml"),
    out: Annotated[Path | None, typer.Option("--out", "-o")] = None,
) -> None:
    """Parse the contract sources named in workspace.yaml and write catalog.json."""
    ws = Workspace.load(workspace)
    if not ws.root.is_dir():
        console.print(f"[red]workspace root not found:[/] {ws.root}")
        raise typer.Exit(2)
    catalog = build_catalog(ws)
    target = out or default_catalog_path()
    catalog.save(target)
    complete = sum(1 for e in catalog.operations.values() if e.chain_complete)
    console.print(
        f"wrote {target}: {len(catalog.operations)} operations, "
        f"{complete} reach a template, {len(catalog.unrouted_triggers)} triggers unrouted"
    )


def _load(path: Path | None) -> Catalog:
    target = path or default_catalog_path()
    if not target.is_file():
        console.print(f"[red]no catalog at {target}[/]. Run: triage catalog build")
        raise typer.Exit(2)
    cat = Catalog.load(target)
    if warning := cat.staleness_warning():
        console.print(f"[yellow]{warning}[/]", highlight=False)
    return cat


@catalog_app.command("lookup")
def catalog_lookup(
    operation: str,
    catalog: CatalogOpt | None = None,
    routing_key: Annotated[
        bool, typer.Option("--routing-key", help="Treat OPERATION as a routing key")
    ] = False,
) -> None:
    """Print every hop the catalog knows for one operation."""
    cat = _load(catalog)
    entries = cat.by_routing_key(operation) if routing_key else []
    if not routing_key:
        entry = cat.lookup(operation)
        entries = [entry] if entry else []
    if not entries:
        console.print(f"[yellow]not in catalog:[/] {operation}")
        raise typer.Exit(1)
    for e in entries:
        table = Table(title=e.operation, show_header=True, header_style="bold")
        table.add_column("hop")
        table.add_column("value")
        table.add_column("where")
        if e.graphql:
            table.add_row(
                "graphql",
                f"{e.graphql.kind}.{e.graphql.name}",
                f"{e.graphql.file}:{e.graphql.line}",
            )
        else:
            table.add_row("graphql", "[dim]none[/]", "")
        table.add_row("raw routing key", e.raw_routing_key or "[dim]unknown[/]", "")
        if e.enricher:
            table.add_row(
                "enricher",
                ", ".join(e.routing_keys) or "[dim]no routing key literal[/]",
                f"{e.enricher.file}:{e.enricher.line}",
            )
        else:
            table.add_row("enricher", "[dim]none: operation is not enriched[/]", "")
        if e.triggers:
            for t in e.triggers:
                table.add_row(
                    f"trigger {t.trigger_code}",
                    f"{t.event_code} → {' / '.join(t.template_keys)}",
                    f"{t.file}:{t.line}",
                )
        else:
            table.add_row("trigger", "[dim]none: routing key matches no registry row[/]", "")
        if e.templates:
            for tpl in e.templates:
                table.add_row("template", tpl.template_key, f"{tpl.file}:{tpl.line}")
        else:
            table.add_row("template", "[dim]none[/]", "")
        console.print(table)


@catalog_app.command("stats")
def catalog_stats(catalog: CatalogOpt | None = None) -> None:
    """Counts per hop, and where the chain breaks."""
    cat = _load(catalog)
    ops = list(cat.operations.values())
    table = Table(title=f"catalog {cat.group} ({cat.built_at:%Y-%m-%d %H:%M})")
    table.add_column("measure")
    table.add_column("count", justify="right")
    table.add_row("operations", str(len(ops)))
    table.add_row("  with graphql definition", str(sum(1 for e in ops if e.graphql)))
    table.add_row("  with enricher", str(sum(1 for e in ops if e.enricher)))
    table.add_row("  with routing key", str(sum(1 for e in ops if e.routing_keys)))
    table.add_row("  with trigger row", str(sum(1 for e in ops if e.triggers)))
    table.add_row("  reaching a template", str(sum(1 for e in ops if e.chain_complete)))
    table.add_row("trigger rows no operation routes to", str(len(cat.unrouted_triggers)))
    console.print(table)
