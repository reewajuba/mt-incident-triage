"""Case bundles: every log read of one triage run, saved so the run can be replayed.

A read is keyed by what was sent (indices and body), so a replay must send the same
searches: windows are absolute, never "the last N minutes". The bundle holds raw
log lines (customer data): it lives outside the repo, readable by the owner only.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from triage.logs.client import LogSourceError, SearchClient
from triage.logs.compile import CompiledQuery
from triage.logs.runner import LogSearch

CASES_DIR = Path.home() / ".triage" / "cases"
_READS = "reads.jsonl"
_HYPOTHESES = "hypotheses.json"


class NotRecordedError(LogSourceError):
    """A replay asked for a read the bundle does not hold."""


def _key(compiled: CompiledQuery) -> str:
    sent = json.dumps({"indices": compiled.indices, "body": compiled.body}, sort_keys=True)
    return hashlib.sha256(sent.encode()).hexdigest()


class CaseBundle:
    """The folder of one Case: its log reads, and later its run's other files."""

    def __init__(self, path: Path) -> None:
        """Open (or start) a bundle.

        @param path - The Case's folder, e.g. ~/.triage/cases/<case id>
        """
        self.path = path

    def start_recording(self) -> None:
        """Forget the reads and Hypotheses of an earlier run: a bundle holds one run."""
        for name in (_READS, _HYPOTHESES):
            (self.path / name).unlink(missing_ok=True)

    def save_case(self, case_json: str) -> None:
        """Keep the Case as the run filled it in, so a replay sends the same searches.

        @param case_json - The Case, as JSON
        """
        self._write("case.json", case_json)

    def load_case(self) -> str | None:
        """The Case this bundle was recorded for.

        @returns The Case as JSON, or None when the bundle holds none
        """
        return self._read("case.json")

    def save_hypotheses(self, hypotheses_json: str) -> None:
        """Keep the run's Hypotheses, so a replay checks the same phrases it recorded.

        @param hypotheses_json - The Hypotheses, as JSON
        """
        self._write(_HYPOTHESES, hypotheses_json)

    def load_hypotheses(self) -> str | None:
        """The Hypotheses the recorded run proposed.

        @returns The Hypotheses as JSON, or None when the bundle holds none
        """
        return self._read(_HYPOTHESES)

    def record(self, compiled: CompiledQuery, response: dict[str, Any]) -> None:
        """Save one read.

        @param compiled - What was sent
        @param response - What the cluster answered
        """
        self._folder()
        file = self.path / _READS
        record = {
            "key": _key(compiled),
            "indices": compiled.indices,
            "body": compiled.body,
            "response": response,
        }
        with file.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")
        file.chmod(0o600)

    def _folder(self) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        self.path.chmod(0o700)

    def _write(self, name: str, text: str) -> None:
        self._folder()
        file = self.path / name
        file.write_text(text, encoding="utf-8")
        file.chmod(0o600)

    def _read(self, name: str) -> str | None:
        file = self.path / name
        return file.read_text(encoding="utf-8") if file.is_file() else None

    def recorder(self, inner: SearchClient) -> _Recorder:
        """A client that searches through `inner` and saves every read here.

        @param inner - The live client
        @returns The recording client
        """
        return _Recorder(self, inner)

    def replayer(self) -> _Replayer:
        """A client that answers only from this bundle's reads; it never calls the cluster.

        @returns The replaying client
        """
        return _Replayer(self._load())

    def _load(self) -> dict[str, dict[str, Any]]:
        file = self.path / _READS
        if not file.is_file():
            return {}
        reads = (json.loads(line) for line in file.read_text(encoding="utf-8").splitlines())
        return {r["key"]: r["response"] for r in reads}


def bundle_search(bundle: CaseBundle, *, replay: bool) -> LogSearch:
    """The log search of one Case's run: live and recording, or replaying the bundle.

    @param bundle - The Case's bundle
    @param replay - Answer only from the bundle; never call the cluster
    @returns The search (single searches are not snapshotted: the bundle is the record)
    """
    if replay:
        return LogSearch(client=bundle.replayer(), snapshot_dir=None)
    bundle.start_recording()
    search = LogSearch(snapshot_dir=None)
    search.client = bundle.recorder(search.client)
    return search


class _Recorder:
    def __init__(self, bundle: CaseBundle, inner: SearchClient) -> None:
        self._bundle = bundle
        self._inner = inner

    def search(self, compiled: CompiledQuery) -> dict[str, Any]:
        response = self._inner.search(compiled)
        self._bundle.record(compiled, response)
        return response


class _Replayer:
    def __init__(self, reads: dict[str, dict[str, Any]]) -> None:
        self._reads = reads

    def search(self, compiled: CompiledQuery) -> dict[str, Any]:
        try:
            return self._reads[_key(compiled)]
        except KeyError:
            raise NotRecordedError(
                f"this search is not in the Case bundle (indices {','.join(compiled.indices)}); "
                "replay sends only the searches the recorded run sent",
            ) from None
