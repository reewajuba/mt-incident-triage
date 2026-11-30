"""Seams: catalog entry -> Expected chain; Timeline + Expected chain -> Gaps.

Entries copy what `triage catalog lookup` printed on 2026-11-29 for the two
operations of the live trace 788bbf41… (exportReportingFonts, exportCompleted);
channel flags copy mt-notification-service's trigger-registry seed (H-1 in-app
and email; B-2 in-app only).
"""

from __future__ import annotations

from pathlib import Path

from triage.catalog.models import (
    Catalog,
    Enricher,
    OperationEntry,
    TemplateMapping,
    TriggerRow,
)
from triage.diagnosis.gap import (
    ExpectedChain,
    expected_chain,
    find_gap,
    template_chain,
    trigger_chain,
)
from triage.logs.timeline import Entry, Timeline

ENRICHER = "mt-audit-log-resolver-service/src/enrichment"
TRIGGERS = "mt-notification-service/src/config/database/trigger-registry.seed.data.ts"

EXPORT_COMPLETED = OperationEntry(
    operation="exportCompleted",
    raw_routing_key="raw.exportCompleted",
    enricher=Enricher(operation="exportCompleted", file=ENRICHER, line=1),
    routing_keys=["export.completed"],
    triggers=[
        TriggerRow(
            trigger_code="H-1",
            event_code="export_completed",
            routing_key="export.completed",
            template_keys=["notifExportReady"],
            file=TRIGGERS,
            line=1,
            in_app=True,
            email=True,
        ),
    ],
    templates=[TemplateMapping(template_key="notifExportReady", file="mtf-emailer", line=1)],
)
EXPORT_REPORTING_FONTS = OperationEntry(
    operation="exportReportingFonts",
    raw_routing_key="raw.exportReportingFonts",
    enricher=Enricher(operation="exportReportingFonts", file=ENRICHER, line=1),
)
INVITATION_EXPIRED = TriggerRow(
    trigger_code="B-2",
    event_code="user_invitation_expired",
    routing_key="user.invitation.expired",
    file=TRIGGERS,
    line=1,
    in_app=True,
)
CATALOG = Catalog(
    group="mtf-nextgen",
    root=Path(".."),
    operations={"exportCompleted": EXPORT_COMPLETED},
    unrouted_triggers=[INVITATION_EXPIRED],
)
EMAIL = ["EMAIL_PUBLISHED", "EMAIL_SENT"]
IN_APP = ["BEACON_SENT"]


def test_after_the_trigger_the_chain_splits_into_one_branch_per_enabled_channel() -> None:
    assert expected_chain(EXPORT_COMPLETED) == ExpectedChain(
        trunk=["RAW_PUBLISHED", "ENRICHED", "DISPATCH_INBOUND"],
        branches={"email": EMAIL, "in_app": IN_APP},
    )


def test_an_enriched_operation_without_a_trigger_row_ends_at_enriched() -> None:
    assert expected_chain(EXPORT_REPORTING_FONTS) == ExpectedChain(
        trunk=["RAW_PUBLISHED", "ENRICHED"],
        branches={},
    )


def test_an_email_template_without_an_operation_expects_the_email_branch() -> None:
    # notifByofLicenceWarning was renamed by a notification-service migration (A-6 ->
    # notifGlobalByofLicenceExpiring); the catalog of 29 Nov does not know it.
    email_only = ExpectedChain(trunk=["DISPATCH_INBOUND"], branches={"email": EMAIL})

    assert template_chain(CATALOG, "notifExportReady") == (email_only, True)
    assert template_chain(CATALOG, "notifByofLicenceWarning") == (email_only, False)


def test_a_trigger_code_gives_the_branches_its_channels_enable() -> None:
    assert trigger_chain(CATALOG, ["B-2"]) == ExpectedChain(
        trunk=["DISPATCH_INBOUND"],
        branches={"in_app": IN_APP},
    )
    assert trigger_chain(CATALOG, ["X-9"]) is None


def _timeline(*hops: tuple[str, str, str]) -> Timeline:
    """Entries as (service, hop, headline); "" hop for a line that proves none."""
    return Timeline(
        trace_id="788bbf4149021ae6742e4e8b7583f691",
        correlation_id="b7345d6b-382a-423e-bcd0-b574e731449a",
        operation="exportCompleted",
        entries=[
            Entry(
                timestamp=f"2026-11-27T13:00:0{i}.000Z",
                service=service,
                headline=headline,
                level="info",
                ref=f"telegraf-2026.11.27/doc-{i}",
                hop=hop,
            )
            for i, (service, hop, headline) in enumerate(hops)
        ],
    )


RAW = ("resolver", "RAW_PUBLISHED", "Audit resolver event received")
ENRICHED = ("resolver", "ENRICHED", "Published enriched audit event")
INBOUND = ("notification", "DISPATCH_INBOUND", "Dispatch engine message received")
PUBLISHED = ("notification", "EMAIL_PUBLISHED", "Email dispatched to MTF emailer exchange")
BEACON = ("notification", "BEACON_SENT", "Beacon signal request succeeded")
SENT = ("emailer", "EMAIL_SENT", "Message sent: 010001a227f21039 template: enNotifExportReady")


def test_a_branch_that_stops_has_its_gap_while_the_other_branch_finished() -> None:
    # Shape of 27 Nov: the email was published, the emailer threw
    # TemplateMissingException; the in-app notification went out.
    timeline = _timeline(
        RAW, ENRICHED, INBOUND, PUBLISHED, BEACON,
        ("emailer", "", "Template missing for templateKey: en_notifExportReady"),
    )

    (gap,) = find_gap(timeline, expected_chain(EXPORT_COMPLETED))

    assert (gap.hop, gap.kind, gap.after) == ("EMAIL_SENT", "missing", "EMAIL_PUBLISHED")
    assert gap.last_seen is not None
    assert gap.last_seen.ref == "telegraf-2026.11.27/doc-3"


def test_a_trace_that_starts_mid_branch_has_its_gap_after_the_furthest_hop() -> None:
    # Shape of a4c05378…, 27 Nov: the trace holds emailer lines only.
    timeline = _timeline(
        ("emailer", "EMAIL_PUBLISHED", "Message recieved on queue: mtf_email_consumer:email"),
        ("emailer", "", "Template missing for templateKey: en_notifByofLicenceWarning"),
    )
    chain, _ = template_chain(CATALOG, "notifByofLicenceWarning")

    gaps = find_gap(timeline, chain)

    assert [(g.hop, g.after) for g in gaps] == [("EMAIL_SENT", "EMAIL_PUBLISHED")]


def test_an_in_app_send_that_failed_is_a_gap_even_when_the_email_went_out() -> None:
    timeline = _timeline(
        RAW, ENRICHED, INBOUND, PUBLISHED, SENT,
        ("notification", "", "Beacon signal request failed"),
    )

    gaps = find_gap(timeline, expected_chain(EXPORT_COMPLETED))

    assert [(g.hop, g.after) for g in gaps] == [("BEACON_SENT", "DISPATCH_INBOUND")]


def test_recipients_all_excluded_leave_the_in_app_branch_unreached() -> None:
    # Shape of 761d07ca…, 28 Nov: B-2, every recipient lacked the permission.
    timeline = _timeline(
        INBOUND,
        ("notification", "", "Recipient excluded: missing required permissions"),
    )
    chain = trigger_chain(CATALOG, ["B-2"])
    assert chain is not None

    gaps = find_gap(timeline, chain)

    assert [(g.hop, g.after) for g in gaps] == [("BEACON_SENT", "DISPATCH_INBOUND")]


def test_a_trunk_that_stops_has_one_gap_and_no_branch_gaps() -> None:
    gaps = find_gap(_timeline(RAW), expected_chain(EXPORT_COMPLETED))

    assert [(g.hop, g.after) for g in gaps] == [("ENRICHED", "RAW_PUBLISHED")]


def test_a_timeline_that_shows_every_expected_hop_has_no_gap() -> None:
    # The live Timeline of b7345d6b… (29 Nov).
    timeline = _timeline(RAW, ENRICHED, INBOUND, PUBLISHED, BEACON, SENT)

    assert find_gap(timeline, expected_chain(EXPORT_COMPLETED)) == []
