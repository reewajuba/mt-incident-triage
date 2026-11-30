"""Eval: phase 3 done criterion. The 10 cases of gaps.jsonl run through the graph end to end.

Each case is recorded once as a Case bundle (live, read-only, needs a fresh
Dashboards cookie), then replayed from the bundle: the run must pause for approval,
resume on approval and store a Report naming the case's hand-checked Gap. Replay
reads no cluster; the model is called live (needs the LLM in .env). Reports go to a
temporary store, not ~/.triage/reports.db. Run with `make eval-cases`.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from triage.cases.bundle import CASES_DIR, CaseBundle, bundle_search
from triage.cases.reports import ReportStore
from triage.cases.run import Case, TriageRun
from triage.core.config import Settings
from triage.core.providers import build_llm
from triage.diagnosis.gap import load_catalog

if os.environ.get("TRIAGE_EVAL_CASES") != "1":
    pytest.skip("graph runs with a live model: run with `make eval-cases`", allow_module_level=True)

CASES_FILE = Path(__file__).with_name("gaps.jsonl")
RESULTS_DIR = Path.home() / ".triage" / "evals"


def _case(c: dict[str, Any]) -> Case:
    return Case(
        case_id=c["id"],
        complaint=c["note"],
        correlation_id=c["correlation_id"],
        text=c.get("trigger"),
        start=datetime.fromisoformat(c["start"]),
        end=datetime.fromisoformat(c["end"]),
    )


async def _replay(c: dict[str, Any], tmp: Path) -> dict[str, Any]:
    case = _case(c)
    bundle = CaseBundle(CASES_DIR / case.case_id)
    catalog = load_catalog()
    llm = build_llm(Settings.load())
    store = ReportStore(tmp / "reports.db")
    async with llm:
        if bundle.load_case() is None:
            recording = TriageRun(bundle_search(bundle, replay=False), catalog, llm, store,
                                  bundle=bundle, checkpoints=tmp / "record.db")
            bundle.save_case(case.model_dump_json(indent=1))
            await recording.start(case, run_id=f"{case.case_id}-record")
        run = TriageRun(bundle_search(bundle, replay=True), catalog, llm, store,
                        bundle=bundle, replay=True, checkpoints=tmp / "runs.db")
        paused = await run.start(case, run_id=case.case_id)
        if paused.status != "awaiting_approval":
            return {"got": paused.status, "stop": paused.stop, "tokens": paused.tokens,
                    "pass": False}
        done = await run.resume(paused.run_id, approved=True)
    found = [r for r in store.search(case.case_id.replace("-", " ")) if r.case_id == case.case_id]
    gap = found[0].gap if found else ""
    hops = sorted(g.split()[0] for g in gap.split("; ") if g)
    want = [c["expect"]] if c["expect"] else []
    return {"got": ", ".join(hops) or None, "status": done.status, "tokens": paused.tokens,
            "root_cause": found[0].root_cause if found else "",
            "pass": done.status == "stored" and hops == want}


async def test_every_case_replays_pauses_resumes_and_stores_a_report_naming_its_gap(
    tmp_path: Path,
) -> None:
    cases = [json.loads(line) for line in CASES_FILE.read_text().splitlines() if line.strip()]
    results = []
    for c in cases:
        results.append({"id": c["id"], "expect": c["expect"], **await _replay(c, tmp_path)})

    print()
    for r in results:
        mark = "PASS" if r["pass"] else "MISS"
        print(f"{mark}  {r['id']:<44} expect {r['expect'] or 'no Gap':<12} "
              f"got {r['got'] or 'no Gap':<14} tokens {r['tokens']:>5}  "
              f"cause {r.get('root_cause') or '-'}")
    passed = sum(r["pass"] for r in results)
    print(f"cases eval: {passed}/{len(results)} · tokens {sum(r['tokens'] for r in results)}")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"cases-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in results), encoding="utf-8")

    assert passed == len(results), f"{passed}/{len(results)}; results in {path}"
