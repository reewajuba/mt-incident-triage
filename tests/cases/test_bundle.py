"""Seam: a Case bundle. A run recorded live replays to the same answer without the cluster.

The fake cluster answers like pre-prod OpenSearch: one emailer line of trace
788bbf41… (29 Nov shape) for any search that selects the emailer's deployment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.cases.fakes import FakeCluster, emailer_line
from triage.cases.bundle import CaseBundle, NotRecordedError
from triage.diagnosis.answer import answer_timeline
from triage.logs import ServiceMap
from triage.logs.runner import LogSearch

TRACE = "788bbf4149021ae6742e4e8b7583f691"
CORR = "b7345d6b-382a-423e-bcd0-b574e731449a"
START = datetime(2026, 11, 29, 15, 30, tzinfo=UTC)
END = datetime(2026, 11, 29, 15, 40, tzinfo=UTC)
SENT = emailer_line(
    "doc-1", "2026-11-29T15:35:05.255Z", "Message sent: 0100 template: enNotifExportReady",
    CORR, TRACE,
)


def _answer(search: LogSearch) -> list[tuple[str, str, list[str]]]:
    answer = answer_timeline(search, None, correlation_id=CORR, start=START, end=END)
    return [(t.trace_id, t.correlation_id, [e.ref for e in t.entries]) for t in answer.timelines]


def test_a_recorded_run_replays_to_the_same_timelines_without_the_cluster(tmp_path: Path) -> None:
    smap = ServiceMap.load()
    cluster = FakeCluster([SENT])
    bundle = CaseBundle(tmp_path / "case")
    live = _answer(LogSearch(smap, client=bundle.recorder(cluster), snapshot_dir=None))
    searches = cluster.searches

    replayed = _answer(
        LogSearch(smap, client=CaseBundle(tmp_path / "case").replayer(), snapshot_dir=None),
    )

    assert live == [(TRACE, CORR, ["telegraf-2026.11.29/doc-1"])]
    assert replayed == live
    assert cluster.searches == searches


def test_a_read_the_bundle_does_not_hold_fails_as_not_recorded(tmp_path: Path) -> None:
    smap = ServiceMap.load()
    bundle = CaseBundle(tmp_path / "case")
    _answer(LogSearch(smap, client=bundle.recorder(FakeCluster([SENT])), snapshot_dir=None))
    replay = LogSearch(smap, client=bundle.replayer(), snapshot_dir=None)

    with pytest.raises(NotRecordedError):
        answer_timeline(replay, None, correlation_id="another-id", start=START, end=END)
