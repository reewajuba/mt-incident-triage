"""Eval: phase 2 done criterion. find_gap names the right Hop for at least 9 of 10 cases.

Each case in gaps.jsonl is a real pre-prod correlation id with a hand-checked
outcome: null (no Gap) or the Hop where it stopped. A case scores only when the
tool finds an Expected chain and its Gap matches; "no Expected chain" is a miss.

Live, read-only searches (needs a fresh Dashboards cookie and the catalog). Run
with `make eval-gaps`; skipped otherwise. Log retention is about 30 days, so cases
expire; every search is snapshotted under ~/.triage/snapshots/logs/.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from triage.diagnosis.gap import chain_for, find_gap, load_catalog
from triage.logs.runner import LogSearch
from triage.logs.timeline import find_timelines

if os.environ.get("TRIAGE_EVAL_LIVE") != "1":
    pytest.skip("live log searches: run with `make eval-gaps`", allow_module_level=True)

CASES_FILE = Path(__file__).with_name("gaps.jsonl")
RESULTS_DIR = Path.home() / ".triage" / "evals"
PASS_MARK = 9


def _diagnose(case: dict[str, Any], search: LogSearch) -> dict[str, Any]:
    timelines = find_timelines(
        search,
        correlation_id=case["correlation_id"],
        text=case.get("trigger"),
        last_minutes=None,
        start=datetime.fromisoformat(case["start"]),
        end=datetime.fromisoformat(case["end"]),
    )
    asked = [t for t in timelines if t.correlation_id == case["correlation_id"]] or timelines
    # A scheduled run shares one correlation id across many events: the case names
    # the trigger of the event it means.
    if case.get("trigger"):
        asked = [t for t in asked if case["trigger"] in t.triggers]
    if not asked:
        return {"got": "no Timeline", "hops": [], "source": "", "pass": False}
    timeline = asked[0]
    chain, source = chain_for(timeline, load_catalog())
    if chain is None:
        return {"got": "no Expected chain", "hops": timeline.hops, "source": source, "pass": False}
    gaps = sorted(g.hop for g in find_gap(timeline, chain))
    want = [case["expect"]] if case["expect"] else []
    got = ", ".join(gaps) or None
    return {"got": got, "hops": timeline.hops, "source": source, "pass": gaps == want}


def test_find_gap_names_the_right_hop_for_at_least_nine_of_ten() -> None:
    cases = [json.loads(line) for line in CASES_FILE.read_text().splitlines() if line.strip()]
    search = LogSearch()
    results = [{"id": c["id"], "expect": c["expect"], **_diagnose(c, search)} for c in cases]

    print()
    for r in results:
        mark = "PASS" if r["pass"] else "MISS"
        print(f"{mark}  {r['id']:<44} expect {r['expect'] or 'no Gap':<12} "
              f"got {r['got'] or 'no Gap':<18} hops {'→'.join(r['hops']) or '-'}")
    passed = sum(r["pass"] for r in results)
    print(f"gaps eval: {passed}/{len(results)} (pass mark {PASS_MARK})")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    stamp = f"{now.strftime('%Y%m%dT%H%M%S')}{now.microsecond // 1000:03d}Z"
    path = RESULTS_DIR / f"gaps-{stamp}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in results), encoding="utf-8")

    assert passed >= PASS_MARK, f"{passed}/{len(results)}; results in {path}"
