"""Seams: catalog entry -> Expected chain; Timeline + Expected chain -> Gap.

Entries copy what `triage catalog lookup` printed on 2026-11-29 for the two
operations of the live trace 788bbf41… (exportReportingFonts, exportCompleted).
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
from triage.diagnosis.gap import expected_chain, find_gap, template_chain
from triage.logs.timeline import Entry, Timeline

ENRICHER = "mt-audit-log-resolver-service/src/enrichment"
TRIGGERS = "mt-notification-service/src/seeds"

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
        ),
    ],
    templates=[TemplateMapping(template_key="notifExportReady", file="mtf-emailer", line=1)],
)
EXPORT_REPORTING_FONTS = OperationEntry(
    operation="exportReportingFonts",
    raw_routing_key="raw.exportReportingFonts",
    enricher=Enricher(operation="exportReportingFonts", file=ENRICHER, line=1),
)


def test_an_operation_that_reaches_an_email_template_expects_the_email_hops() -> None:
    assert expected_chain(EXPORT_COMPLETED) == [
        "RAW_PUBLISHED",
        "ENRICHED",
        "DISPATCH_INBOUND",
        "EMAIL_PUBLISHED",
        "EMAIL_SENT",
    ]


def test_an_enriched_operation_without_a_trigger_row_ends_at_enriched() -> None:
    assert expected_chain(EXPORT_REPORTING_FONTS) == ["RAW_PUBLISHED", "ENRICHED"]


def test_an_email_template_without_an_operation_expects_the_email_hops() -> None:
    # notifByofLicenceWarning was renamed by a notification-service migration (A-6 ->
    # notifGlobalByofLicenceExpiring); the catalog of 29 Nov does not know it.
    catalog = Catalog(
        group="mtf-nextgen",
        root=Path(".."),
        operations={"exportCompleted": EXPORT_COMPLETED},
    )
    email = ["DISPATCH_INBOUND", "EMAIL_PUBLISHED", "EMAIL_SENT"]

    assert template_chain(catalog, "notifExportReady") == (email, True)
    assert template_chain(catalog, "notifByofLicenceWarning") == (email, False)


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


def test_the_first_expected_hop_not_observed_is_the_gap() -> None:
    # Shape of 27 Nov: notification published the email; the emailer threw
    # TemplateMissingException and never sent it.
    timeline = _timeline(
        ("resolver", "RAW_PUBLISHED", "Audit resolver event received"),
        ("resolver", "ENRICHED", "Published enriched audit event"),
        ("notification", "DISPATCH_INBOUND", "Dispatch engine message received"),
        ("notification", "EMAIL_PUBLISHED", "Email dispatched to MTF emailer exchange"),
        ("emailer", "", "Template missing for templateKey: en_notifExportReady"),
    )

    gap = find_gap(timeline, expected_chain(EXPORT_COMPLETED))

    assert gap is not None
    assert (gap.hop, gap.kind, gap.after) == ("EMAIL_SENT", "missing", "EMAIL_PUBLISHED")
    assert gap.last_seen is not None
    assert gap.last_seen.ref == "telegraf-2026.11.27/doc-3"


def test_a_trace_that_starts_mid_chain_has_its_gap_after_the_furthest_hop() -> None:
    # Shape of a4c05378…, 27 Nov: the trace holds emailer lines only. The emailer
    # received the email (EMAIL_PUBLISHED) and failed on the template.
    timeline = _timeline(
        ("emailer", "EMAIL_PUBLISHED", "Message recieved on queue: mtf_email_consumer:email"),
        ("emailer", "", "Template missing for templateKey: en_notifByofLicenceWarning"),
    )

    gap = find_gap(timeline, expected_chain(EXPORT_COMPLETED))

    assert gap is not None
    assert (gap.hop, gap.after) == ("EMAIL_SENT", "EMAIL_PUBLISHED")


def test_a_timeline_that_shows_every_expected_hop_has_no_gap() -> None:
    # The live Timeline of b7345d6b… (29 Nov), in-app Hop included.
    timeline = _timeline(
        ("resolver", "RAW_PUBLISHED", "Audit resolver event received"),
        ("resolver", "ENRICHED", "Published enriched audit event"),
        ("notification", "DISPATCH_INBOUND", "Dispatch engine message received"),
        ("notification", "EMAIL_PUBLISHED", "Email dispatched to MTF emailer exchange"),
        ("notification", "BEACON_SENT", "Beacon signal request succeeded"),
        ("emailer", "EMAIL_SENT", "Message sent: 010001a227f21039 template: enNotifExportReady"),
    )

    assert find_gap(timeline, expected_chain(EXPORT_COMPLETED)) is None
