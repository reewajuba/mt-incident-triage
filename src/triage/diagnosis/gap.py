"""Expected chain from the catalog, and Gaps: where a Timeline stopped short of it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from triage.catalog.build import default_catalog_path
from triage.catalog.models import Catalog, OperationEntry, TriggerRow
from triage.logs.services import HopName
from triage.logs.timeline import Entry, Timeline

# The Hops of each channel after DISPATCH_INBOUND. Push has no Hop yet.
_EMAIL: list[HopName] = ["EMAIL_PUBLISHED", "EMAIL_SENT"]
_IN_APP: list[HopName] = ["BEACON_SENT"]


@dataclass(frozen=True)
class ExpectedChain:
    """A trunk of Hops, then one branch per channel the trigger enables (in parallel)."""

    trunk: list[HopName]
    branches: dict[str, list[HopName]] = field(default_factory=dict)

    def text(self) -> str:
        """The chain as one line, e.g. "RAW_PUBLISHED → … ⇒ email: … | in_app: …"."""
        trunk = " → ".join(self.trunk)
        branches = " | ".join(f"{name}: {' → '.join(h)}" for name, h in self.branches.items())
        return f"{trunk} ⇒ {branches}" if branches else trunk


@dataclass(frozen=True)
class Gap:
    """The first expected Hop on the trunk or on one branch that the Timeline does not show."""

    hop: HopName
    kind: Literal["missing"]
    after: str  # the Hop before it on the chain, "" when it is the first
    last_seen: Entry | None  # the line that proves `after`, to cite


def _all_rows(catalog: Catalog) -> list[TriggerRow]:
    return [r for e in catalog.operations.values() for r in e.triggers] + catalog.unrouted_triggers


def _branches(rows: Iterable[TriggerRow]) -> dict[str, list[HopName]]:
    rows = list(rows)
    branches: dict[str, list[HopName]] = {}
    if any(r.email and r.template_keys for r in rows):
        branches["email"] = list(_EMAIL)
    if any(r.in_app for r in rows):
        branches["in_app"] = list(_IN_APP)
    return branches


def expected_chain(entry: OperationEntry) -> ExpectedChain:
    """The Hops an Operation's notification should pass through, from its contracts.

    @param entry - The catalog entry of the Operation
    @returns The trunk, and a branch per channel its trigger rows enable
    """
    if entry.enricher is None:
        return ExpectedChain(trunk=["RAW_PUBLISHED"])
    if not entry.triggers:
        return ExpectedChain(trunk=["RAW_PUBLISHED", "ENRICHED"])
    return ExpectedChain(
        trunk=["RAW_PUBLISHED", "ENRICHED", "DISPATCH_INBOUND"],
        branches=_branches(entry.triggers),
    )


def trigger_chain(catalog: Catalog, codes: list[str]) -> ExpectedChain | None:
    """The chain from the trigger rows a Timeline names, when it names no Operation.

    Scheduled events reach the notification service in a trace of their own, so the
    trigger code it logs is what says which channels were meant.

    @param catalog - The operation catalog
    @param codes - Trigger codes seen on the Timeline, e.g. ["B-2"]
    @returns The chain from DISPATCH_INBOUND, or None when no code is in the catalog
    """
    rows = [r for r in _all_rows(catalog) if r.trigger_code in codes]
    if not rows:
        return None
    return ExpectedChain(trunk=["DISPATCH_INBOUND"], branches=_branches(rows))


def template_chain(catalog: Catalog, template: str) -> tuple[ExpectedChain, bool]:
    """The email branch, for a Timeline that names a template but no Operation or trigger.

    Some emails reach the emailer without passing the resolver in the same trace,
    so only the template says what was meant to happen.

    @param catalog - The operation catalog
    @param template - The template key, locale prefix removed
    @returns The chain, and whether any trigger row or template map knows the key
    """
    key = template.lower()
    known = any(key in (t.lower() for t in r.template_keys) for r in _all_rows(catalog)) or any(
        t.template_key.lower() == key for e in catalog.operations.values() for t in e.templates
    )
    return ExpectedChain(trunk=["DISPATCH_INBOUND"], branches={"email": list(_EMAIL)}), known


def find_gap(timeline: Timeline, chain: ExpectedChain) -> list[Gap]:
    """Compare a Timeline with its Expected chain.

    A later Hop proves the earlier ones happened (a trace can start mid-chain). So a
    Gap is the Hop right after the furthest one observed: on the trunk when no branch
    was reached, else on each branch that did not finish.

    @param timeline - The observed Timeline (entries labelled with Hops)
    @param chain - Its Expected chain
    @returns The Gaps; empty when every expected Hop was observed
    """
    proof = {e.hop: e for e in timeline.entries if e.hop}

    def furthest(hops: list[HopName]) -> int:
        return max((i for i, hop in enumerate(hops) if hop in proof), default=-1)

    def gap(hops: list[HopName], at: int, before: str) -> Gap:
        after = hops[at - 1] if at else before
        return Gap(hop=hops[at], kind="missing", after=after, last_seen=proof.get(after))

    branch_reached = any(furthest(hops) >= 0 for hops in chain.branches.values())
    trunk_at = furthest(chain.trunk) + 1
    if not branch_reached and trunk_at < len(chain.trunk):
        return [gap(chain.trunk, trunk_at, "")]
    end = chain.trunk[-1] if chain.trunk else ""
    return [
        gap(hops, at, end)
        for hops in chain.branches.values()
        if (at := furthest(hops) + 1) < len(hops)
    ]


def load_catalog() -> Catalog | None:
    """The catalog `triage catalog build` wrote, or None when there is none yet.

    @returns The catalog, or None
    """
    path = default_catalog_path()
    return Catalog.load(path) if path.is_file() else None


def chain_for(timeline: Timeline, catalog: Catalog | None) -> tuple[ExpectedChain | None, str]:
    """The Expected chain of a Timeline, and where it came from.

    From the Operation when the catalog knows it, else from the trigger codes the
    notification service logged, else from the email template.

    @param timeline - The observed Timeline
    @param catalog - The operation catalog, or None when none is built
    @returns The chain (None when nothing names one), and a short source text
    """
    if catalog is None:
        return None, "Expected chain: no catalog (run: triage catalog build)"
    entry = catalog.lookup(timeline.operation) if timeline.operation else None
    if entry is not None:
        return expected_chain(entry), f"Operation {timeline.operation}"
    by_trigger = trigger_chain(catalog, timeline.triggers)
    if by_trigger is not None:
        return by_trigger, f"No Operation named; trigger {', '.join(timeline.triggers)}"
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
    lines = [f"  {source} · Expected: {chain.text()}"]
    gaps = find_gap(timeline, chain)
    if not gaps:
        lines.append("  No Gap: every expected Hop was observed")
    for gap in gaps:
        proof = f", last proof [{gap.last_seen.ref}]" if gap.last_seen else ""
        lines.append(f"  Gap: {gap.hop} {gap.kind} after {gap.after or 'the start'}{proof}")
    if gaps:
        lines.append("  A missing line can also be one the service did not log.")
    return "\n".join(lines)
