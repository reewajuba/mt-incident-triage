"""Seam: the Report store. An approved Report is found again by the words of a later Case."""

from __future__ import annotations

from pathlib import Path

from triage.cases.reports import Report, ReportStore

BEACON = Report(
    case_id="b2-in-app-beacon-failed",
    title="Scheduled B-2 in-app notifications not delivered",
    gap="BEACON_SENT missing after DISPATCH_INBOUND",
    root_cause="The beacon service refused the signal: Beacon signal request failed",
    body="Trigger B-2, 29 Nov 06:00 UTC run. 77 lines: Failed to deliver in-app notification.",
)
TEMPLATE = Report(
    case_id="byof-expired-template-missing",
    title="BYOF licence expired email not sent",
    gap="EMAIL_SENT missing after EMAIL_PUBLISHED",
    root_cause="TemplateMissingException for notifByofLicenceExpired",
    body="The emailer has no template for the key the notification service sent.",
)


def test_a_stored_report_is_found_by_the_words_of_a_similar_case(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    store.save(BEACON)
    store.save(TEMPLATE)

    found = store.search("B-2 in-app notification BEACON_SENT not delivered")

    assert [r.case_id for r in found][:1] == ["b2-in-app-beacon-failed"]


def test_words_no_report_holds_find_nothing(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    store.save(BEACON)

    assert store.search("invoice payment declined") == []
