"""Run a LogQuery end to end: compile, search, render, snapshot."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import structlog

from triage.logs.client import DEFAULT_COOKIE_FILE, LogClient, SearchClient, cookie_sources
from triage.logs.compile import CompiledQuery, compile_neighbours, compile_query
from triage.logs.query import LogQuery
from triage.logs.render import LogView, render
from triage.logs.services import ServiceMap

SNAPSHOT_DIR = Path.home() / ".triage" / "snapshots" / "logs"
logger = structlog.get_logger(__name__)


class LogSearch:
    """The one entry point the CLI, the chat and the MCP server share."""

    def __init__(
        self,
        smap: ServiceMap | None = None,
        client: SearchClient | None = None,
        snapshot_dir: Path | None = SNAPSHOT_DIR,
    ) -> None:
        """Create a search.

        @param smap - Service map; defaults to the packaged logs.yaml (or $TRIAGE_LOGS_MAP)
        @param client - Read-only client; defaults to the Dashboards proxy with the
            session from Chrome, then the cookie file at $TRIAGE_COOKIE_FILE or
            ~/.triage/opensearch-session.header ($TRIAGE_COOKIE_SOURCE=auto|chrome|file).
            A Case bundle's recorder or replayer also fits
        @param snapshot_dir - Where each run is saved; None disables snapshots
        """
        map_path = os.environ.get("TRIAGE_LOGS_MAP")
        self.smap = smap or ServiceMap.load(Path(map_path) if map_path else None)
        if client is None:
            base_url = self.smap.dashboards.base_url
            cookie_file = Path(os.environ.get("TRIAGE_COOKIE_FILE", str(DEFAULT_COOKIE_FILE)))
            mode = os.environ.get("TRIAGE_COOKIE_SOURCE", "auto")
            client = LogClient(
                base_url,
                cookie_sources(mode, urlparse(base_url).hostname or "", cookie_file),
                tls_name=self.smap.dashboards.tls_name,
            )
        self.client = client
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
        around = compile_neighbours(response.get("hits", {}).get("hits", []), self.smap)
        neighbours = self.client.search(around) if around is not None else None
        if neighbours is not None:
            found = neighbours.get("hits", {})
            total = int(found.get("total", {}).get("value", 0))
            if total > len(found.get("hits", [])):
                # Events cut off here cannot be rebuilt or checked against every filter.
                logger.warning("neighbours_cut_off", lines=total, returned=len(found["hits"]))
        view = render(q, response, self.smap, now=now, neighbours=neighbours)
        if self.snapshot_dir is not None:
            view.snapshot = self._save(q, compiled, response, around, neighbours, now)
        return view

    def _save(
        self,
        q: LogQuery,
        compiled: CompiledQuery,
        response: dict[str, Any],
        around: CompiledQuery | None,
        neighbours: dict[str, Any] | None,
        now: datetime,
    ) -> Path:
        assert self.snapshot_dir is not None
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(q.model_dump_json().encode()).hexdigest()[:8]
        path = self.snapshot_dir / f"{now.strftime('%Y%m%dT%H%M%SZ')}-{digest}.json"
        record = {
            "ran_at": now.isoformat(),
            "query": q.model_dump(mode="json"),
            "indices": compiled.indices,
            "body": compiled.body,
            "response": response,
        }
        if around is not None:
            record["neighbours"] = {
                "indices": around.indices,
                "body": around.body,
                "response": neighbours,
            }
        path.write_text(json.dumps(record, indent=1), encoding="utf-8")
        path.chmod(0o600)
        return path
