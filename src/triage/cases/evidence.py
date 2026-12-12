"""What a run shows the model: the Timeline's evidence, and the contracts it ran against.

A scheduled run's Timeline can hold a thousand lines; the model gets the lines that
prove a Hop and the warnings and errors, each kind once with its count.
"""

from __future__ import annotations

from triage.catalog.models import Catalog, TriggerRow
from triage.diagnosis.answer import Diagnosis
from triage.evidence.redact import redact
from triage.logs.timeline import Timeline

MAX_KINDS = 40


def evidence_text(found: Diagnosis) -> str:
    """The Timeline of a Diagnosis as the model reads it: header, chain, Gaps, key lines.

    @param found - The asked Timeline's Diagnosis
    @returns Redacted text (secrets masked, emails kept)
    """
    t = found.timeline
    out = [
        f"Timeline {t.correlation_id or '(no correlation id)'} · trace {t.trace_id or 'none'} "
        f"· {len(t.entries)} lines",
        f"Hops seen: {' → '.join(t.hops) or 'none'}",
        found.source,
    ]
    if found.chain is not None:
        out.append(f"Expected: {found.chain.text()}")
    out += [f"Gap: {g.hop} {g.kind} after {g.after or 'the start'}" for g in found.gaps]
    if found.chain is not None and not found.gaps:
        out.append("No Gap: every expected Hop was observed")
    out += [f"Note: {n}" for n in t.notes]

    kinds: dict[tuple[str, str, str, str], list[str]] = {}
    for e in t.entries:
        if e.hop or e.level.lower() in ("error", "warn", "warning"):
            kinds.setdefault((e.service, e.level, e.hop, e.headline[:200]), []).append(e.ref)
    out.append("Lines that prove a Hop, and warnings and errors (first seen first):")
    for (service, level, hop, headline), refs in list(kinds.items())[:MAX_KINDS]:
        count = f" ×{len(refs)}" if len(refs) > 1 else ""
        out.append(f"- {service} {level} {hop} {headline}{count} [{refs[0]}]")
    if len(kinds) > MAX_KINDS:
        out.append(f"- … {len(kinds) - MAX_KINDS} more kinds not shown")
    return redact("\n".join(out))


def _row(r: TriggerRow) -> str:
    channels = ", ".join(c for c, on in (("email", r.email), ("in_app", r.in_app),
                                         ("push", r.push)) if on) or "none"
    templates = ", ".join(r.template_keys) or "none"
    return (f"trigger {r.trigger_code} ({r.event_code}) on routing key {r.routing_key}: "
            f"channels {channels}; templates {templates} [{r.file}:{r.line}]")


def contract_text(t: Timeline, catalog: Catalog | None) -> str:
    """The catalog's contracts for a Timeline: its Operation, trigger rows and templates.

    @param t - The asked Timeline
    @param catalog - The operation catalog, or None when none is built
    @returns Lines citing contract files, or why there are none
    """
    if catalog is None:
        return "No catalog (run: triage catalog build)."
    rows = [r for e in catalog.operations.values() for r in e.triggers] + catalog.unrouted_triggers
    out: list[str] = []
    entry = catalog.lookup(t.operation) if t.operation else None
    if entry is not None:
        enricher = (f"enricher [{entry.enricher.file}:{entry.enricher.line}]"
                    if entry.enricher else "no enricher")
        out.append(f"Operation {entry.operation}: {enricher}; routing keys "
                   f"{', '.join(entry.routing_keys) or 'none'}")
        out += [_row(r) for r in entry.triggers]
        out += [f"template {m.template_key} [{m.file}:{m.line}]" for m in entry.templates]
    out += [_row(r) for r in rows if r.trigger_code in t.triggers and _row(r) not in out]
    if t.template:
        key = t.template.lower()
        using = [r for r in rows if key in (k.lower() for k in r.template_keys)]
        maps = [m for e in catalog.operations.values() for m in e.templates
                if m.template_key.lower() == key]
        if not using and not maps:
            out.append(f"Template {t.template}: on no trigger row and in no template map "
                       "(renamed or removed?)")
        out += [_row(r) for r in using if _row(r) not in out]
        out += [f"template {m.template_key} [{m.file}:{m.line}]" for m in maps]
    body = "\n".join(out) or "No Operation, trigger code or template named on the Timeline."
    if warning := catalog.staleness_warning():
        return f"Note: {warning}\n{body}"
    return body
