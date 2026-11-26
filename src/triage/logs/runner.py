"""Run a LogQuery end to end: compile, search, render, snapshot."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from triage.logs.client import DEFAULT_COOKIE_FILE, LogClient
from triage.logs.compile import compile_query
from triage.logs.query import LogQuery
from triage.logs.render import LogView, render
from triage.logs.services import ServiceMap

SNAPSHOT_DIR = Path.home() / ".triage" / "snapshots" / "logs"


class LogSearch:
    """The one entry point the CLI, the chat and the MCP server share."""

    def __init__(
        self,
        smap: ServiceMap | None = None,
        client: LogClient | None = None,
        snapshot_dir: Path | None = SNAPSHOT_DIR,
    ) -> None:
        """Create a search.

        @param smap - Service map; defaults to the packaged logs.yaml (or $TRIAGE_LOGS_MAP)
        @param client - Read-only client; defaults to the Dashboards proxy with the
            cookie file at $TRIAGE_COOKIE_FILE or ~/.triage/opensearch-session.header
        @param snapshot_dir - Where each run is saved; None disables snapshots
        """
        map_path = os.environ.get("TRIAGE_LOGS_MAP")
        self.smap = smap or ServiceMap.load(Path(map_path) if map_path else None)
        cookie = Path(os.environ.get("TRIAGE_COOKIE_FILE", str(DEFAULT_COOKIE_FILE)))
        self.client = client or LogClient(
            self.smap.dashboards.base_url,
            cookie,
            tls_name=self.smap.dashboards.tls_name,
        )
        self.snapshot_dir = snapshot_dir

    def run(self, q: LogQuery, *, now: datetime | None = None) -> LogView:
        """Run the query and save a snapshot.

        @param q - The query
        @param now - Current UTC time; defaults to the clock
        @returns The rendered view
        """
        now = now or datetime.now(UTC)
        compiled = compile_query(q, self.smap, now=now)
        response = self.client.search(compiled)
        view = render(q, response, self.smap, now=now)
        if self.snapshot_dir is not None:
            view.snapshot = self._save(q, compiled.indices, compiled.body, response, now)
        return view

    def _save(
        self,
        q: LogQuery,
        indices: list[str],
        body: dict[str, object],
        response: dict[str, object],
        now: datetime,
    ) -> Path:
        assert self.snapshot_dir is not None
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(q.model_dump_json().encode()).hexdigest()[:8]
        path = self.snapshot_dir / f"{now.strftime('%Y%m%dT%H%M%SZ')}-{digest}.json"
        record = {
            "ran_at": now.isoformat(),
            "query": q.model_dump(mode="json"),
            "indices": indices,
            "body": body,
            "response": response,
        }
        path.write_text(json.dumps(record, indent=1), encoding="utf-8")
        path.chmod(0o600)
        return path
