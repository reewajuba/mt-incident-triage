"""The Timeline page: Timelines, Expected chain and Gaps as one standalone HTML file.

Secrets are masked (emails kept, as in MCP replies) and every log text is escaped, so
a log line can never become markup. The file holds customer data: it is written
outside the repo, readable by the owner only.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Literal

from triage.catalog.models import Catalog
from triage.diagnosis.gap import ExpectedChain, Gap, chain_for, find_gap
from triage.evidence.redact import redact_timelines
from triage.logs.timeline import PIPELINE, Timeline

PAGE_DIR = Path.home() / ".triage" / "timelines"

HopState = Literal["reached", "implied", "gap", "unreached"]


def _e(text: str) -> str:
    return escape(text, quote=True)


def _services(t: Timeline) -> list[str]:
    seen = {e.service for e in t.entries}
    return [s for s in PIPELINE if s in seen] + sorted(seen - set(PIPELINE))


def chain_states(
    t: Timeline,
    chain: ExpectedChain,
    gaps: list[Gap],
) -> list[tuple[str, list[tuple[str, HopState]]]]:
    """Each expected Hop with what the Timeline says about it, trunk first, then each branch.

    `implied` is a Hop not seen but proven by a later one on the same path; `unreached`
    is a Hop after a Gap.

    @param t - The observed Timeline
    @param chain - Its Expected chain
    @param gaps - Its Gaps, from find_gap
    @returns ("trunk" or the branch name, [(Hop, state)]) rows
    """
    seen = set(t.hops)
    gap_hops = {g.hop for g in gaps}
    branch_seen = any(h in seen for hops in chain.branches.values() for h in hops)

    def states(hops: list[str], later_seen: bool) -> list[tuple[str, HopState]]:
        out: list[tuple[str, HopState]] = []
        for i, hop in enumerate(hops):
            state: HopState
            if hop in seen:
                state = "reached"
            elif later_seen or any(h in seen for h in hops[i + 1 :]):
                state = "implied"
            elif hop in gap_hops:
                state = "gap"
            else:
                state = "unreached"
            out.append((hop, state))
        return out

    rows = [("trunk", states(list(chain.trunk), branch_seen))]
    rows += [(name, states(list(hops), False)) for name, hops in chain.branches.items()]
    return rows


def _chain_html(rows: list[tuple[str, list[tuple[str, HopState]]]]) -> str:
    out = []
    for name, hops in rows:
        pills = '<span class="arrow">→</span>'.join(
            f'<span class="pill {state}" title="{state}">{_e(hop)}</span>' for hop, state in hops
        )
        out.append(f'<div class="chain-row"><span class="branch">{_e(name)}</span>{pills}</div>')
    return '<div class="chain">' + "".join(out) + "</div>"


def _timeline_html(t: Timeline, catalog: Catalog | None, asked: str, anchor: str) -> str:
    chain, source = chain_for(t, catalog)
    gaps = find_gap(t, chain) if chain is not None else []
    first, last = t.entries[0].timestamp, t.entries[-1].timestamp
    services = _services(t)
    mark = ' <span class="asked">asked</span>' if asked and t.correlation_id == asked else ""

    parts = [
        f'<section class="timeline" id="{anchor}">',
        f"<h2>{_e(t.correlation_id or '(no correlation id)')}{mark}</h2>",
        '<p class="meta">'
        f"trace <code>{_e(t.trace_id or '(none found)')}</code> · {len(t.entries)} lines · "
        f"{_e(first[:10])} {_e(first[11:23])} → {_e(last[11:23])} UTC</p>",
        f'<p class="source">{_e(source)}</p>',
    ]
    if chain is not None:
        parts.append(_chain_html(chain_states(t, chain, gaps)))
        if gaps:
            parts += [
                '<ul class="gaps">',
                *(
                    f"<li><b>Gap: {_e(g.hop)}</b> {_e(g.kind)} after {_e(g.after or 'the start')}"
                    + (f" · last proof <code>{_e(g.last_seen.ref)}</code>" if g.last_seen else "")
                    + "</li>"
                    for g in gaps
                ),
                "</ul>",
                '<p class="hint">A missing line can also be one the service did not log.</p>',
            ]
        else:
            parts.append('<p class="ok">No Gap: every expected Hop was observed.</p>')
    parts += [f'<p class="note">Note: {_e(n)}</p>' for n in t.notes]
    parts.append(
        '<label class="filter"><input type="checkbox" class="only-hops"> '
        "Only lines that prove a Hop</label>",
    )

    head = "".join(f"<th>{_e(s)}</th>" for s in services)
    rows = []
    for e in t.entries:
        cls = " ".join(
            c
            for c in ("hop" if e.hop else "", "error" if e.level.lower() == "error" else "")
            if c
        )
        badge = f'<span class="pill reached">{_e(e.hop)}</span> ' if e.hop else ""
        cell = (
            f'{badge}<span class="level">{_e(e.level)}</span> {_e(e.headline)}'
            f'<span class="ref">{_e(e.ref)}</span>'
        )
        cells = "".join(f"<td>{cell}</td>" if s == e.service else "<td></td>" for s in services)
        rows.append(f'<tr class="{cls}"><td class="time">{_e(e.timestamp[11:23])}</td>{cells}</tr>')
    parts.append(
        f'<table><thead><tr><th class="time">UTC</th>{head}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></section>",
    )
    return "\n".join(parts)


def _summary(t: Timeline, catalog: Catalog | None) -> str:
    chain, _ = chain_for(t, catalog)
    if chain is None:
        return "no Expected chain"
    gaps = find_gap(t, chain)
    return ", ".join(f"Gap {g.hop}" for g in gaps) if gaps else "no Gap"


def render_page(
    timelines: list[Timeline],
    catalog: Catalog | None,
    *,
    asked: str = "",
    window: tuple[str, str] = ("", ""),
    now: datetime | None = None,
) -> str:
    """The Timelines of one search as a standalone HTML page (no scripts, no external files).

    @param timelines - From find_timelines, raw; secrets are masked here
    @param catalog - The operation catalog, or None when none is built
    @param asked - The correlation id the user asked about, marked on the page
    @param window - The searched window (start, end)
    @param now - When the page was made, UTC
    @returns The HTML text
    """
    clean = redact_timelines(timelines)
    made = (now or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M UTC")
    title = f"Timeline {asked or (clean[0].trace_id if clean else '')}".strip()
    nav = "".join(
        f'<li><a href="#t{i}">{_e(t.correlation_id or "(no correlation id)")}</a> · '
        f"{len(t.entries)} lines · {_e(_summary(t, catalog))}</li>"
        for i, t in enumerate(clean)
    )
    body = "\n".join(_timeline_html(t, catalog, asked, f"t{i}") for i, t in enumerate(clean))
    span = f"{_e(window[0])} → {_e(window[1])}" if window[0] else ""
    warning = catalog.staleness_warning(now=now) if catalog is not None else None
    banner = f'\n<p class="note">{_e(warning)}</p>' if warning else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{_e(title)}</title><style>{_CSS}</style></head><body>
<header><h1>{_e(title)}</h1>
<p class="meta">Window {span} · made {made} · secrets masked, emails kept ·
holds customer data: do not share</p>{banner}
<ul class="nav">{nav}</ul></header>
{body}
</body></html>
"""


def write_page(html: str, name: str, *, directory: Path = PAGE_DIR) -> Path:
    """Save a page where only the owner can read it.

    @param html - From render_page
    @param name - A correlation id or trace_id, used in the file name
    @param directory - Where pages are kept
    @returns The file written
    """
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    safe = re.sub(r"[^A-Za-z0-9-]", "", name)[:40] or "timeline"
    path = directory / f"{stamp}-{safe}.html"
    path.write_text(html, encoding="utf-8")
    path.chmod(0o600)
    return path


_CSS = """
:root{--ink:#0f172a;--muted:#64748b;--line:#e2e8f0;--bg:#f8fafc;--ok:#15803d;--okbg:#dcfce7;
--imp:#166534;--impbg:#f0fdf4;--gap:#b91c1c;--gapbg:#fee2e2;--off:#94a3b8;--offbg:#f1f5f9}
*{box-sizing:border-box}
body{font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink);
background:var(--bg);margin:0;padding:24px}
h1{font-size:20px;margin:0 0 4px}
h2{font-size:16px;margin:0 0 4px;font-family:ui-monospace,monospace}
header,section{background:#fff;border:1px solid var(--line);border-radius:8px;padding:16px;
margin-bottom:16px}
.meta,.source,.hint{color:var(--muted);margin:2px 0}
.nav{margin:8px 0 0;padding-left:18px}.nav a{font-family:ui-monospace,monospace}
.asked{font:600 11px sans-serif;background:#dbeafe;color:#1e40af;border-radius:4px;
padding:1px 6px;vertical-align:middle}
.chain{margin:10px 0}.chain-row{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin:4px 0}
.branch{width:64px;color:var(--muted);font-size:12px}.arrow{color:var(--off)}
.pill{font:600 11px ui-monospace,monospace;border-radius:4px;padding:2px 6px;
border:1px solid transparent;white-space:nowrap}
.pill.reached{background:var(--okbg);color:var(--ok)}
.pill.implied{background:var(--impbg);color:var(--imp);border-style:dashed;border-color:#86efac}
.pill.gap{background:var(--gapbg);color:var(--gap);border-color:var(--gap)}
.pill.unreached{background:var(--offbg);color:var(--off)}
.gaps{margin:6px 0;color:var(--gap)}.ok{color:var(--ok);font-weight:600}
.note{background:#fef9c3;border-radius:4px;padding:4px 8px;margin:6px 0}
.filter{display:inline-block;margin:8px 0;color:var(--muted);cursor:pointer}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:12px}
th{text-align:left;position:sticky;top:0;background:#fff;border-bottom:2px solid var(--line);
padding:4px 6px}
td{vertical-align:top;border-bottom:1px solid var(--line);padding:4px 6px;
overflow-wrap:anywhere}
.time{width:110px;white-space:nowrap;font-family:ui-monospace,monospace;color:var(--muted)}
tr.hop td{background:#f0fdf4}tr.error td{background:#fef2f2}
.level{color:var(--muted);font-size:11px;text-transform:uppercase}
.ref{display:block;color:var(--off);font:10px ui-monospace,monospace}
section:has(.only-hops:checked) tbody tr:not(.hop){display:none}
code{font-family:ui-monospace,monospace}
"""
