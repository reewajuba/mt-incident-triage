"""Seam: the Report store.

An approved Report is found again by the words of a later question, and by the keys
of a later Case (its Gap Hops, template, trigger codes and Operation).
"""

from __future__ import annotations

from pathlib import Path

from triage.cases.reports import CaseKeys, Report, ReportStore

BEACON = Report(
    case_id="b2-in-app-beacon-failed",
    title="Scheduled B-2 in-app notifications not delivered",
    gap="BEACON_SENT missing after DISPATCH_INBOUND",
    root_cause="The beacon service refused the signal: Beacon signal request failed",
    body="Trigger B-2, 29 Nov 06:00 UTC run. 77 lines: Failed to deliver in-app notification.",
    keys=CaseKeys(gap_hops=("BEACON_SENT",), triggers=("B-2",)),
)
TEMPLATE = Report(
    case_id="byof-expired-template-missing",
    title="BYOF licence expired email not sent",
    gap="EMAIL_SENT missing after EMAIL_PUBLISHED",
    root_cause="TemplateMissingException for notifByofLicenceExpired",
    body="The emailer has no template for the key the notification service sent.",
    keys=CaseKeys(gap_hops=("EMAIL_SENT",), template="notifByofLicenceExpired"),
)
WARNING = Report(
    case_id="byof-warning-template-missing-1",
    title="BYOF licence warning email not sent",
    gap="EMAIL_SENT missing after EMAIL_PUBLISHED",
    root_cause="",
    body="Template missing for templateKey: en_notifByofLicenceWarning",
    keys=CaseKeys(gap_hops=("EMAIL_SENT",), template="notifByofLicenceWarning"),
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


def test_only_a_report_sharing_the_cases_gap_hop_is_similar(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    store.save(BEACON)
    store.save(TEMPLATE)

    found = store.similar(CaseKeys(gap_hops=("EMAIL_SENT",), template="notifByofLicenceWarning"))

    assert [r.case_id for r in found] == ["byof-expired-template-missing"]


def test_a_report_sharing_more_keys_ranks_first(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    store.save(TEMPLATE)
    store.save(WARNING)

    found = store.similar(CaseKeys(gap_hops=("EMAIL_SENT",), template="notifByofLicenceWarning"))

    assert [r.case_id for r in found] == [
        "byof-warning-template-missing-1", "byof-expired-template-missing",
    ]


def test_a_case_never_finds_its_own_report_and_still_gets_the_limit(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    for case_id in ("byof-warning-template-missing-1", "older-1", "older-2", "older-3"):
        store.save(Report(case_id=case_id, title=case_id, gap=WARNING.gap, root_cause="",
                          body="", keys=WARNING.keys))

    found = store.similar(WARNING.keys, exclude_case="byof-warning-template-missing-1", limit=3)

    assert sorted(r.case_id for r in found) == ["older-1", "older-2", "older-3"]


def test_a_delivered_report_with_the_same_template_and_trigger_is_not_similar(
    tmp_path: Path,
) -> None:
    store = ReportStore(tmp_path / "reports.db")
    store.save(Report(case_id="export-delivered", title="export email sent", gap="",
                      root_cause="", body="",
                      keys=CaseKeys(template="notifExportReady", triggers=("H-1",))))

    found = store.similar(CaseKeys(gap_hops=("EMAIL_SENT",), template="notifExportReady",
                                   triggers=("H-1",)))

    assert found == []


def test_a_case_without_a_gap_has_no_similar_reports(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    store.save(WARNING)

    assert store.similar(CaseKeys(template="notifByofLicenceWarning")) == []
