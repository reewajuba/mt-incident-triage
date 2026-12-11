"""Seam: the read-only client, driven through a fake HTTP transport.

The client talks to the Dashboards console proxy. Whatever path it is given,
the proxy method must be GET, and only read paths may pass.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from triage.logs import CompiledQuery
from triage.logs.chrome import ChromeCookieError
from triage.logs.client import LogClient, NotAllowedError, SessionExpiredError, cookie_sources

BASE = "https://dashboards.example/_dashboards"
COOKIE_VALUE = "security_authentication=Fe26.2**fake-session-value"


@pytest.fixture
def cookie_file(tmp_path: Path) -> Path:
    f = tmp_path / "session.header"
    f.write_text(f"Cookie: {COOKIE_VALUE}\n", encoding="utf-8")
    return f


def _client(cookie_file: Path, handler: httpx.MockTransport) -> LogClient:
    return LogClient(BASE, cookie_file, transport=handler)


def test_search_goes_through_the_proxy_as_get_with_the_session_cookie(
    cookie_file: Path,
) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    client = _client(cookie_file, httpx.MockTransport(handle))
    compiled = CompiledQuery(indices=["telegraf-*", "mtconnectapi-*"], body={"size": 1})

    result = client.search(compiled)

    assert result == {"hits": {"total": {"value": 0}, "hits": []}}
    (req,) = seen
    assert req.url.path == "/_dashboards/api/console/proxy"
    assert req.url.params["path"] == "telegraf-*,mtconnectapi-*/_search"
    assert req.url.params["method"] == "GET"
    assert req.headers["cookie"] == COOKIE_VALUE
    assert req.headers["osd-xsrf"] == "true"
    assert json.loads(req.content) == {"size": 1}


@pytest.mark.parametrize(
    "path",
    [
        "_bulk",
        "telegraf-2026.11.24/_doc/1",
        "telegraf-*/_delete_by_query",
        "telegraf-*/_update_by_query",
        "_search/scroll",
        "telegraf-*/_search?scroll=1m",
        "_cluster/settings",
        "_security/user",
        "telegraf-*",
    ],
)
def test_write_and_admin_paths_are_refused_before_any_request(
    cookie_file: Path,
    path: str,
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"request was sent for {path}")

    client = _client(cookie_file, httpx.MockTransport(handle))

    with pytest.raises(NotAllowedError):
        client.request(path)


@pytest.mark.parametrize(
    "path",
    [
        "_cat/indices?h=index&s=index",
        "telegraf-2026.11.24/_field_caps?fields=*",
        "mtf-authorizer-app-*/_mapping",
        "telegraf-*,mtconnectapi-*/_count",
    ],
)
def test_read_paths_are_allowed(cookie_file: Path, path: str) -> None:
    client = _client(cookie_file, httpx.MockTransport(lambda r: httpx.Response(200, json={})))

    assert client.request(path) == {}


def test_expired_session_says_so_without_leaking_the_cookie(cookie_file: Path) -> None:
    client = _client(
        cookie_file,
        httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "Unauthorized"})),
    )

    with pytest.raises(SessionExpiredError) as info:
        client.search(CompiledQuery(indices=["telegraf-*"], body={}))

    assert str(cookie_file) in str(info.value)
    assert "Fe26" not in str(info.value)


def test_missing_cookie_file_is_a_session_error(tmp_path: Path) -> None:
    client = LogClient(
        BASE,
        tmp_path / "absent.header",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
    )

    with pytest.raises(SessionExpiredError, match="absent.header"):
        client.request("_cat/indices")


# --- Where the session comes from: Chrome first, then the cookie file ---

CHROME_VALUE = "security_authentication=Fe26.2**from-chrome"
HOST = "dashboards.example"


def _chrome_has_session(host: str) -> str:
    assert host == HOST
    return CHROME_VALUE


def _chrome_has_none(host: str) -> str:
    raise ChromeCookieError(f"no Chrome session for {host}: open Dashboards in Chrome and log in")


def test_auto_sends_the_chrome_session_when_chrome_has_one(cookie_file: Path) -> None:
    seen: list[httpx.Request] = []
    client = LogClient(
        BASE,
        cookie_sources("auto", HOST, cookie_file, chrome=_chrome_has_session),
        transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})),
    )

    client.request("_cat/indices")

    assert seen[0].headers["cookie"] == CHROME_VALUE


def test_auto_falls_back_to_the_cookie_file_when_chrome_has_none(cookie_file: Path) -> None:
    seen: list[httpx.Request] = []
    client = LogClient(
        BASE,
        cookie_sources("auto", HOST, cookie_file, chrome=_chrome_has_none),
        transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})),
    )

    client.request("_cat/indices")

    assert seen[0].headers["cookie"] == COOKIE_VALUE


def test_expired_chrome_session_says_log_in_with_chrome(cookie_file: Path) -> None:
    client = LogClient(
        BASE,
        cookie_sources("auto", HOST, cookie_file, chrome=_chrome_has_session),
        transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})),
    )

    with pytest.raises(SessionExpiredError) as info:
        client.request("_cat/indices")

    assert "session from Chrome has expired" in str(info.value)
    assert "log in again" in str(info.value)
    assert "Fe26" not in str(info.value)


def test_no_session_anywhere_names_every_place_it_looked(tmp_path: Path) -> None:
    client = LogClient(
        BASE,
        cookie_sources("auto", HOST, tmp_path / "absent.header", chrome=_chrome_has_none),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
    )

    with pytest.raises(SessionExpiredError) as info:
        client.request("_cat/indices")

    assert "no Chrome session for dashboards.example" in str(info.value)
    assert "absent.header" in str(info.value)
