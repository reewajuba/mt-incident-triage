"""Seam: one triage run of a Case, through the graph, with a fake cluster and a fake model.

Shape of a4c05378…, 27 Nov: the emailer received the email, then had no template
for it, so the email was never sent (Gap EMAIL_SENT).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from tests.cases.fakes import FakeCluster, FakeModel, emailer_line
from tests.diagnosis.test_gap import CATALOG
from triage.cases.bundle import CaseBundle
from triage.cases.reports import CaseKeys, ReportStore
from triage.cases.run import Case, TriageRun
from triage.logs import ServiceMap
from triage.logs.runner import LogSearch

TRACE = "a4c05378d1e2f3a4b5c6d7e8f9a0b1c2"
CORR = "a4c05378-0c1d-4e2f-8a9b-0c1d2e3f4a5b"
LINES = [
    emailer_line("doc-1", "2026-11-27T23:55:12.286Z",
                 "Message recieved on queue: mtf_email_consumer:email Message:{}", CORR, TRACE),
    emailer_line("doc-2", "2026-11-27T23:55:12.290Z",
                 "Template missing for templateKey: en_notifByofLicenceWarning", CORR, TRACE),
]
CASE = Case(
    case_id="byof-warning",
    complaint="Org 42 did not get the BYOF licence warning email on 27 Nov",
    correlation_id=CORR,
    start=datetime(2026, 11, 27, 23, 50, tzinfo=UTC),
    end=datetime(2026, 11, 28, 0, 10, tzinfo=UTC),
)
CAUSE = "The emailer has no template notifByofLicenceWarning"
HYPOTHESES = {"hypotheses": [{"cause": CAUSE, "service": "emailer", "check": "Template missing"}]}


def _run(tmp_path: Path, store: ReportStore) -> TriageRun:
    search = LogSearch(ServiceMap.load(), client=FakeCluster(LINES), snapshot_dir=None)
    return TriageRun(search, CATALOG, FakeModel(HYPOTHESES), store,
                     checkpoints=tmp_path / "runs.db")


async def test_a_run_pauses_with_a_draft_naming_the_gap_and_stores_nothing(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")

    paused = await _run(tmp_path, store).start(CASE)

    assert paused.status == "awaiting_approval"
    assert "Gap: EMAIL_SENT" in paused.draft
    assert CAUSE in paused.draft
    assert paused.tokens == 120
    assert store.search("EMAIL_SENT template") == []


async def test_an_approved_run_stores_its_report(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    paused = await _run(tmp_path, store).start(CASE)

    done = await _run(tmp_path, store).resume(paused.run_id, approved=True)

    assert done.status == "stored"
    (report,) = store.search("EMAIL_SENT template")
    assert report.case_id == "byof-warning"
    assert report.gap.startswith("EMAIL_SENT missing")
    assert report.root_cause == CAUSE


async def test_a_replay_checks_the_recorded_hypotheses_without_the_model(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    bundle = CaseBundle(tmp_path / "case")
    live = TriageRun(_recording(bundle, FakeCluster(LINES)), CATALOG,
                     FakeModel(HYPOTHESES), store, bundle=bundle, checkpoints=tmp_path / "a.db")
    await live.start(CASE)

    replay = TriageRun(LogSearch(ServiceMap.load(), client=bundle.replayer(), snapshot_dir=None),
                       CATALOG, FakeModel(), store, bundle=bundle, replay=True,
                       checkpoints=tmp_path / "b.db")
    paused = await replay.start(CASE)

    assert paused.tokens == 0
    assert f"{CAUSE} — `Template missing` in emailer: 2 matching lines" in paused.draft
    assert f"**Root cause:** {CAUSE}" in paused.draft


def _recording(bundle: CaseBundle, cluster: FakeCluster) -> LogSearch:
    bundle.start_recording()
    return LogSearch(ServiceMap.load(), client=bundle.recorder(cluster), snapshot_dir=None)


async def test_a_rejected_run_stores_nothing(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    paused = await _run(tmp_path, store).start(CASE)

    done = await _run(tmp_path, store).resume(paused.run_id, approved=False)

    assert done.status == "rejected"
    assert store.search("EMAIL_SENT template") == []


async def test_an_approved_report_is_similar_to_a_later_case_at_the_same_gap(
    tmp_path: Path,
) -> None:
    store = ReportStore(tmp_path / "reports.db")
    paused = await _run(tmp_path, store).start(CASE)
    await _run(tmp_path, store).resume(paused.run_id, approved=True)

    later = CaseKeys(gap_hops=("EMAIL_SENT",), template="notifByofLicenceWarning")

    assert [r.case_id for r in store.similar(later)] == ["byof-warning"]


async def test_a_case_run_again_does_not_list_its_own_report_as_similar(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    first = await _run(tmp_path, store).start(CASE, run_id="first")
    await _run(tmp_path, store).resume(first.run_id, approved=True)
    other = CASE.model_copy(update={"case_id": "byof-warning-other"})

    again = await _run(tmp_path, store).start(CASE, run_id="again")
    later = await _run(tmp_path, store).start(other, run_id="other")

    assert "## Similar Reports\n- none" in again.draft
    assert "(case byof-warning)" in later.draft
    assert (again.similar, later.similar) == ((), ("byof-warning",))


async def test_a_stored_report_keeps_the_similar_reports_out_of_its_body(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    first = await _run(tmp_path, store).start(CASE, run_id="first")
    await _run(tmp_path, store).resume(first.run_id, approved=True)
    other = CASE.model_copy(update={"case_id": "byof-warning-other"})
    paused = await _run(tmp_path, store).start(other, run_id="other")

    await _run(tmp_path, store).resume(paused.run_id, approved=True)

    (stored,) = store.similar(CaseKeys(gap_hops=("EMAIL_SENT",)), exclude_case="byof-warning")
    assert "(case byof-warning)" in paused.draft
    assert "byof-warning)" not in stored.body
    assert "Similar Reports" not in stored.body
