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


def find_gap(timeline: Timeline, chain: list[HopName]) -> Gap | None:
    """Compare a Timeline with its Expected chain.

    @param timeline - The observed Timeline (entries labelled with Hops)
    @param chain - The Expected chain of its Operation
    @returns The Gap, or None when every expected Hop was observed
    """
    proof = {e.hop: e for e in timeline.entries if e.hop}
    after = ""
    for hop in chain:
        if hop not in proof:
            return Gap(hop=hop, kind="missing", after=after, last_seen=proof.get(after))
        after = hop
    return None


def load_catalog() -> Catalog | None:
    """The catalog `triage catalog build` wrote, or None when there is none yet.

    @returns The catalog, or None
    """
    path = default_catalog_path()
    return Catalog.load(path) if path.is_file() else None


def describe(timeline: Timeline, catalog: Catalog | None) -> str:
    """Operation, Expected chain and Gap of one Timeline, as lines under its header.

    @param timeline - The observed Timeline
    @param catalog - The operation catalog, or None when none is built
    @returns The text (indented two spaces)
    """
    if catalog is None:
        return "  Expected chain: no catalog (run: triage catalog build)"
    if not timeline.operation:
        return "  Operation: not named on these lines (the resolver logs it); no Expected chain"
    entry = catalog.lookup(timeline.operation)
    if entry is None:
        return f"  Operation {timeline.operation}: not in the catalog; no Expected chain"
    chain = expected_chain(entry)
    lines = [f"  Operation {timeline.operation} · Expected: {' → '.join(chain)}"]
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
