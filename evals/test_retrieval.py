"""Eval: tier 3. Does a Case find the right past Reports, and only those?

The 10 Case bundles of gaps.jsonl are replayed into one temporary Report store and
each is approved: that is the corpus (the 5 delivered Cases are in it as wrong
answers). Then each Case of retrieval.jsonl (the 5 with a Gap) is replayed once more
against the whole store, and the similar Reports its run shows the model are scored
against the hand-checked answers:

- recall@3: how many of the `must_find` Reports are in the (at most 3) shown
- MRR: 1 / rank of the first right Report, averaged over the Cases
- noise: Reports shown that are not in `must_find`

Offline: replay reads no cluster, and the stand-in model fails if it is called
(each Case bundle holds its Hypotheses). ~/.triage/reports.db is not touched.
Run with `make eval-retrieval`.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from triage.cases.bundle import CASES_DIR, CaseBundle, bundle_search
from triage.cases.reports import ReportStore
from triage.cases.run import Case, TriageRun
from triage.core.llm import LLMProvider, LLMResponse
from triage.diagnosis.gap import load_catalog

if os.environ.get("TRIAGE_EVAL_RETRIEVAL") != "1":
    pytest.skip("reads the local Case bundles: run with `make eval-retrieval`",
                allow_module_level=True)

CORPUS_FILE = Path(__file__).with_name("gaps.jsonl")
TRUTH_FILE = Path(__file__).with_name("retrieval.jsonl")
RESULTS_DIR = Path.home() / ".triage" / "evals"


class _NoModel(LLMProvider):
    """Stands in for the model; a replay must never call it."""

    name = "none"

    async def generate(
        self, prompt: str, *, system: str = "", temperature: float = 0.7,
    ) -> LLMResponse:
        raise AssertionError("the retrieval eval called the model: a Case bundle lacks "
                             "its Hypotheses")

    async def stream(
        self, prompt: str, *, system: str = "", temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        raise NotImplementedError
        yield ""

    async def close(self) -> None:
        return None


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _bundle(case_id: str) -> tuple[CaseBundle, Case]:
    bundle = CaseBundle(CASES_DIR / case_id)
    saved = bundle.load_case()
    if saved is None:
        pytest.skip(f"no Case bundle for {case_id}: record it with `make eval-cases`")
    return bundle, Case.model_validate_json(saved)


async def _similar(case_id: str, store: ReportStore, tmp: Path, run_id: str,
                   *, approve: bool) -> tuple[str, ...]:
    bundle, case = _bundle(case_id)
    run = TriageRun(bundle_search(bundle, replay=True), load_catalog(), _NoModel(), store,
                    bundle=bundle, replay=True, checkpoints=tmp / "runs.db")
    paused = await run.start(case, run_id=run_id)
    assert paused.status == "awaiting_approval", f"{case_id}: {paused.status} {paused.stop}"
    if approve:
        done = await run.resume(paused.run_id, approved=True)
        assert done.status == "stored", f"{case_id}: {done.status}"
    return paused.similar


def score(shown: tuple[str, ...], must_find: list[str], best: str | None) -> dict[str, Any]:
    """Score what one Case was shown against its hand-checked answer.

    @param shown - Case ids of the similar Reports, in rank order
    @param must_find - Case ids it must be shown
    @param best - The Case id that must rank first, or None when any order is right
    @returns recall, reciprocal rank, noise and whether `best` ranked first
    """
    right = [i for i, c in enumerate(shown, 1) if c in must_find]
    return {
        "recall": len(set(shown) & set(must_find)) / len(must_find) if must_find else 1.0,
        "rr": 1 / right[0] if right else 0.0,
        "noise": [c for c in shown if c not in must_find],
        "best_first": best is None or (shown[:1] == (best,)),
    }


async def test_each_case_is_shown_the_past_reports_like_it_and_no_others(tmp_path: Path) -> None:
    store = ReportStore(tmp_path / "reports.db")
    for c in _lines(CORPUS_FILE):
        await _similar(c["id"], store, tmp_path, f"{c['id']}-corpus", approve=True)

    results = []
    for t in _lines(TRUTH_FILE):
        shown = await _similar(t["case"], store, tmp_path, f"{t['case']}-question",
                               approve=False)
        results.append({"case": t["case"], "shown": shown,
                        **score(shown, t["must_find"], t["best"])})

    print()
    for r in results:
        ok = r["recall"] == 1.0 and not r["noise"] and r["best_first"]
        print(f"{'PASS' if ok else 'MISS'}  {r['case']:<44} recall {r['recall']:.2f} "
              f"rr {r['rr']:.2f} noise {len(r['noise'])}  shown {', '.join(r['shown']) or '-'}")
    n = len(results)
    recall = sum(r["recall"] for r in results) / n
    mrr = sum(r["rr"] for r in results) / n
    noise = sum(len(r["noise"]) for r in results)
    print(f"retrieval eval: recall@3 {recall:.2f} · MRR {mrr:.2f} · noise {noise} · "
          f"best first {sum(r['best_first'] for r in results)}/{n}")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"retrieval-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in results), encoding="utf-8")

    assert (recall, noise) == (1.0, 0), f"results in {path}"
    assert all(r["best_first"] for r in results), f"results in {path}"
