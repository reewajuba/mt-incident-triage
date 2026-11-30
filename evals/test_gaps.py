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

from triage.catalog.models import Catalog
from triage.diagnosis.answer import answer_timeline
from triage.diagnosis.gap import load_catalog
from triage.logs.runner import LogSearch

if os.environ.get("TRIAGE_EVAL_LIVE") != "1":
    pytest.skip("live log searches: run with `make eval-gaps`", allow_module_level=True)

CASES_FILE = Path(__file__).with_name("gaps.jsonl")
RESULTS_DIR = Path.home() / ".triage" / "evals"
PASS_MARK = 9


def _diagnose(case: dict[str, Any], search: LogSearch, catalog: Catalog | None) -> dict[str, Any]:
    answer = answer_timeline(
        search,
        catalog,
        correlation_id=case["correlation_id"],
        text=case.get("trigger"),
        last_minutes=None,
        start=datetime.fromisoformat(case["start"]),
        end=datetime.fromisoformat(case["end"]),
    )
    # A scheduled run shares one correlation id across many events: the case names
    # the trigger of the event it means.
    timeline = answer.asked_timeline(case.get("trigger"))
    if timeline is None:
        return {"got": "no Timeline", "hops": [], "source": "", "pass": False}
    found = answer.diagnose(timeline)
    if found.chain is None:
        return {"got": "no Expected chain", "hops": timeline.hops, "source": found.source,
                "pass": False}
    gaps = sorted(g.hop for g in found.gaps)
    want = [case["expect"]] if case["expect"] else []
    got = ", ".join(gaps) or None
    return {"got": got, "hops": timeline.hops, "source": found.source, "pass": gaps == want}


def test_find_gap_names_the_right_hop_for_at_least_nine_of_ten() -> None:
    cases = [json.loads(line) for line in CASES_FILE.read_text().splitlines() if line.strip()]
    search, catalog = LogSearch(), load_catalog()
    results = [
        {"id": c["id"], "expect": c["expect"], **_diagnose(c, search, catalog)} for c in cases
    ]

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
