"""Expected chain from the catalog, and the Gap: the first expected Hop not observed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from triage.catalog.build import default_catalog_path
from triage.catalog.models import Catalog, OperationEntry
from triage.logs.services import HopName
from triage.logs.timeline import Entry, Timeline


@dataclass(frozen=True)
class Gap:
    """The first Hop of the Expected chain that the Timeline does not show."""

    hop: HopName
    kind: Literal["missing"]
    after: str  # the last expected Hop observed before it, "" when none was
    last_seen: Entry | None  # the line that proves `after`, to cite


def expected_chain(entry: OperationEntry) -> list[HopName]:
    """The Hops an Operation's notification should pass through, from its contracts.

    In-app Hops (NOTIFICATION_CREATED, BEACON_SENT) are not expected: the catalog
    does not know which triggers notify in-app.

    @param entry - The catalog entry of the Operation
    @returns Expected Hops in pipeline order
    """
    chain: list[HopName] = ["RAW_PUBLISHED"]
    if entry.enricher is None:
        return chain
    chain.append("ENRICHED")
    if not entry.triggers:
        return chain
    chain.append("DISPATCH_INBOUND")
    if any(t.template_keys for t in entry.triggers):
        chain += ["EMAIL_PUBLISHED", "EMAIL_SENT"]
    return chain


def template_chain(catalog: Catalog, template: str) -> tuple[list[HopName], bool]:
    """The email part of the chain, for a Timeline that names a template but no Operation.

    Some emails reach the emailer without passing the resolver in the same trace,
    so only the template says what was meant to happen.

    @param catalog - The operation catalog
    @param template - The template key, locale prefix removed
    @returns The expected Hops, and whether any trigger row or template map knows the key
    """
    key = template.lower()
    rows = [r for e in catalog.operations.values() for r in e.triggers]
    rows += catalog.unrouted_triggers
    known = any(key in (t.lower() for t in r.template_keys) for r in rows) or any(
        t.template_key.lower() == key for e in catalog.operations.values() for t in e.templates
    )
    return ["DISPATCH_INBOUND", "EMAIL_PUBLISHED", "EMAIL_SENT"], known


def find_gap(timeline: Timeline, chain: list[HopName]) -> Gap | None:
    """Compare a Timeline with its Expected chain: the Gap is the first expected Hop
    after the furthest one observed.

    @param timeline - The observed Timeline (entries labelled with Hops)
    @param chain - The Expected chain of its Operation
    @returns The Gap, or None when every expected Hop was observed
    """
    proof = {e.hop: e for e in timeline.entries if e.hop}
    # A later Hop proves the earlier ones happened (a trace can start mid-chain),
    # so the Gap is the Hop right after the furthest one observed.
    reached = [i for i, hop in enumerate(chain) if hop in proof]
    nxt = reached[-1] + 1 if reached else 0
    if nxt == len(chain):
        return None
    after = chain[nxt - 1] if nxt else ""
    return Gap(hop=chain[nxt], kind="missing", after=after, last_seen=proof.get(after))


def load_catalog() -> Catalog | None:
    """The catalog `triage catalog build` wrote, or None when there is none yet.

    @returns The catalog, or None
    """
    path = default_catalog_path()
    return Catalog.load(path) if path.is_file() else None


def chain_for(timeline: Timeline, catalog: Catalog | None) -> tuple[list[HopName] | None, str]:
    """The Expected chain of a Timeline, and where it came from.

    From the Operation when the catalog knows it, else from the email template.

    @param timeline - The observed Timeline
    @param catalog - The operation catalog, or None when none is built
    @returns The chain (None when nothing names one), and a short source text
    """
    if catalog is None:
        return None, "Expected chain: no catalog (run: triage catalog build)"
    entry = catalog.lookup(timeline.operation) if timeline.operation else None
    if entry is not None:
        return expected_chain(entry), f"Operation {timeline.operation}"
    if timeline.template:
        chain, known = template_chain(catalog, timeline.template)
        where = "on a trigger row" if known else "not in the catalog: renamed or removed?"
        operation = (
            f"Operation {timeline.operation} not in the catalog"
            if timeline.operation
            else "No Operation named"
        )
        return chain, f"{operation}; template {timeline.template} ({where})"
    if timeline.operation:
        return None, f"Operation {timeline.operation}: not in the catalog"
    return None, "Operation: not named on these lines (the resolver logs it)"


def describe(timeline: Timeline, catalog: Catalog | None) -> str:
    """Operation, Expected chain and Gap of one Timeline, as lines under its header.

    @param timeline - The observed Timeline
    @param catalog - The operation catalog, or None when none is built
    @returns The text (indented two spaces)
    """
    chain, source = chain_for(timeline, catalog)
    if chain is None:
        return f"  {source}; no Expected chain"
    lines = [f"  {source} · Expected: {' → '.join(chain)}"]
    gap = find_gap(timeline, chain)
    if gap is None:
        lines.append("  No Gap: every expected Hop was observed")
    else:
        proof = f", last proof [{gap.last_seen.ref}]" if gap.last_seen else ""
        lines.append(
            f"  Gap: {gap.hop} {gap.kind} after {gap.after or 'the start'}{proof}. "
            "A missing line can also be one the service did not log.",
        )
    return "\n".join(lines)
