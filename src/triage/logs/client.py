"""Read-only client for OpenSearch through the Dashboards console proxy.

Read-only by construction: the proxy method is always GET, and a path must
match the allowlist before anything is sent. The session cookie is read on each
request from its sources (Chrome, then a file, by default) and never logged or
put into an error message.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx
import structlog

from triage.logs.chrome import ChromeCookieError, read_chrome_cookie
from triage.logs.compile import CompiledQuery

logger = structlog.get_logger(__name__)

DEFAULT_COOKIE_FILE = Path.home() / ".triage" / "opensearch-session.header"

_NAME = r"[A-Za-z0-9*,._-]+"
_ALLOWED = re.compile(
    rf"^(_cat/indices(/{_NAME})?|{_NAME}/(_field_caps|_mapping|_search|_count))"
    r"(\?[A-Za-z0-9=&*,._%-]*)?$",
)


JSON = dict[str, Any] | list[Any] | str


class LogSourceError(RuntimeError):
    """The log cluster could not answer."""


class NotAllowedError(LogSourceError):
    """A path outside the read-only allowlist."""


class SessionExpiredError(LogSourceError):
    """No usable session: no source has a cookie, or the cluster said 401/403."""


def check_path(path: str) -> None:
    """Refuse any path that is not a known read.

    @param path - OpenSearch path, optionally with a query string
    @raises NotAllowedError - The path is not on the allowlist
    """
    if not _ALLOWED.match(path) or "scroll" in path:
        raise NotAllowedError(f"{path!r} is not on the read-only allowlist")


class CookieSource(Protocol):
    """Somewhere a Dashboards session cookie can come from."""

    @property
    def where(self) -> str:
        """Where the cookie came from, for messages."""
        ...

    @property
    def remedy(self) -> str:
        """What a person does when the session there is missing or expired."""
        ...

    def read(self) -> str:
        """The Cookie header value.

        @raises SessionExpiredError - No session here (the message says why)
        """
        ...


@dataclass(frozen=True)
class FileCookie:
    """A file holding one line: `Cookie: <value>`."""

    path: Path

    @property
    def where(self) -> str:
        return str(self.path)

    @property
    def remedy(self) -> str:
        return (
            "Log in to Dashboards, copy the Cookie request header, and save it as "
            f"one line `Cookie: <value>` in {self.path}"
        )

    def read(self) -> str:
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            raise SessionExpiredError(f"no cookie file at {self.path}") from None
        value = raw.split(":", 1)[1].strip() if raw.lower().startswith("cookie:") else raw
        if not value:
            raise SessionExpiredError(f"cookie file {self.path} is empty")
        return value


@dataclass(frozen=True)
class ChromeCookie:
    """The session Chrome holds for the Dashboards host (macOS)."""

    host: str
    reader: Callable[[str], str] = read_chrome_cookie

    @property
    def where(self) -> str:
        return "Chrome"

    @property
    def remedy(self) -> str:
        return "Open Dashboards in Chrome and log in again"

    def read(self) -> str:
        try:
            return self.reader(self.host)
        except ChromeCookieError as exc:
            raise SessionExpiredError(str(exc)) from None


def cookie_sources(
    mode: str,
    host: str,
    cookie_file: Path,
    *,
    chrome: Callable[[str], str] = read_chrome_cookie,
) -> list[CookieSource]:
    """The cookie sources to try, in order.

    @param mode - "auto" (Chrome, then the file), "chrome" or "file"
    @param host - Dashboards host name (Chrome cookies are looked up for it)
    @param cookie_file - The cookie file
    @param chrome - Reads Chrome's cookie for a host (injected in tests)
    @returns The sources
    @raises ValueError - Unknown mode
    """
    sources: dict[str, list[CookieSource]] = {
        "auto": [ChromeCookie(host, chrome), FileCookie(cookie_file)],
        "chrome": [ChromeCookie(host, chrome)],
        "file": [FileCookie(cookie_file)],
    }
    if mode not in sources:
        raise ValueError(f"cookie source {mode!r}: use auto, chrome or file")
    return sources[mode]


class SearchClient(Protocol):
    """What a log search needs from the cluster: one `_search`."""

    def search(self, compiled: CompiledQuery) -> dict[str, Any]:
        """Run a compiled `_search`.

        @param compiled - Index list and body from compile_query
        @returns The raw OpenSearch response
        """
        ...


class LogClient:
    """Sends allowlisted reads to OpenSearch via the Dashboards console proxy."""

    def __init__(
        self,
        base_url: str,
        cookies: Path | Sequence[CookieSource] = DEFAULT_COOKIE_FILE,
        *,
        tls_name: str | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        """Create a client.

        @param base_url - Dashboards base, e.g. https://host/_dashboards
        @param cookies - Sources tried in order, or a file holding `Cookie: <value>`
        @param tls_name - Name to verify the TLS certificate against, when the
            host is a load balancer whose cert is issued for another name
        @param transport - Injected transport (tests)
        @param timeout - Seconds per request
        """
        self._proxy = f"{base_url.rstrip('/')}/api/console/proxy"
        self._sources = [FileCookie(cookies)] if isinstance(cookies, Path) else list(cookies)
        self._extensions = {"sni_hostname": tls_name} if tls_name else {}
        self._http = httpx.Client(transport=transport, timeout=timeout)

    def _cookie(self) -> tuple[str, CookieSource]:
        reasons: list[str] = []
        for source in self._sources:
            try:
                return source.read(), source
            except SessionExpiredError as exc:
                reasons.append(str(exc))
        remedies = " Or: ".join(source.remedy for source in self._sources)
        raise SessionExpiredError(f"no Dashboards session ({'; '.join(reasons)}). {remedies}")

    def request(self, path: str, body: dict[str, Any] | None = None) -> JSON:
        """Send one read.

        @param path - Allowlisted OpenSearch path
        @param body - Optional JSON body (a GET body, e.g. a query)
        @returns The parsed JSON response
        @raises NotAllowedError - Path not allowlisted (nothing is sent)
        @raises SessionExpiredError - No cookie, or 401/403
        @raises LogSourceError - Any other failure
        """
        check_path(path)
        cookie, source = self._cookie()
        try:
            response = self._http.post(
                self._proxy,
                params={"path": path, "method": "GET"},
                headers={
                    "Cookie": cookie,
                    "osd-xsrf": "true",
                    "Content-Type": "application/json",
                },
                content=json.dumps(body or {}),
                extensions=self._extensions,
            )
        except httpx.HTTPError as exc:
            raise LogSourceError(f"cannot reach the log cluster: {type(exc).__name__}") from None
        logger.debug("logs_request", path=path, status=response.status_code)
        if response.status_code in (401, 403):
            raise SessionExpiredError(
                f"the log cluster said {response.status_code}: the session from "
                f"{source.where} has expired. {source.remedy}",
            )
        if response.status_code >= 400:
            raise LogSourceError(
                f"the log cluster said {response.status_code}: {response.text[:300]}",
            )
        if "json" not in response.headers.get("content-type", "json"):
            return response.text  # _cat endpoints answer in plain text
        parsed: JSON = response.json()
        return parsed

    def search(self, compiled: CompiledQuery) -> dict[str, Any]:
        """Run a compiled `_search`.

        @param compiled - Index list and body from compile_query
        @returns The raw OpenSearch response
        """
        result = self.request(f"{','.join(compiled.indices)}/_search", compiled.body)
        if not isinstance(result, dict):
            raise LogSourceError("the log cluster answered _search with something other than JSON")
        return result

    def close(self) -> None:
        """Release the HTTP connection pool."""
        self._http.close()
