"""Seam: a Chrome cookie database + the Keychain password -> the Cookie header for Dashboards.

Encrypted values are fixed vectors made with `openssl enc -aes-128-cbc` and a key from
hashlib.pbkdf2_hmac('sha1', password, b'saltysalt', 1003, 16): Chrome's scheme on macOS.
Chrome DB version 24+ puts sha256(host_key) before the value; older versions do not.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from triage.logs.chrome import ChromeCookieError, read_chrome_cookie

HOST = "dashboards.example"
PASSWORD = "test-keychain-pass"
NOW = datetime(2026, 12, 11, 12, 0, 0, tzinfo=UTC)

SESSION_V24 = bytes.fromhex(
    "763130599118154df3c496c0e387fb174a0cfd28d30f91020430094533010b63"
    "7d0ac2a34cbece8363e69653e7cfe4549b3647a590439a1e86c069b7ad1ed039f16e62",
)
SAML_V24 = bytes.fromhex(
    "763130599118154df3c496c0e387fb174a0cfd28d30f91020430094533010b63"
    "7d0ac2634103b98e93419bb4794205fa8c4189",
)
SESSION_OLD = bytes.fromhex(
    "763130a2ee11cf568785c49bf438883fa9841845ca2b36a16141e84c13e203362a628a"
)

# Chrome stores expiry as microseconds since 1601-01-01 UTC; 0 means a session cookie.
_EPOCH_1601 = datetime(1601, 1, 1, tzinfo=UTC)


def _chrome_time(ts: datetime) -> int:
    return int((ts - _EPOCH_1601).total_seconds()) * 1_000_000


TOMORROW = _chrome_time(datetime(2026, 12, 12, tzinfo=UTC))


def _profile(
    root: Path,
    rows: list[tuple[str, str, bytes, int]],
    *,
    version: int = 24,
    name: str = "Default",
) -> Path:
    """A Chrome profile folder with a Cookies DB holding (host, name, encrypted, expires)."""
    folder = root / name
    folder.mkdir(parents=True)
    db = sqlite3.connect(folder / "Cookies")
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.execute("INSERT INTO meta VALUES ('version', ?)", (str(version),))
    db.execute(
        "CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, encrypted_value BLOB,"
        " path TEXT, expires_utc INTEGER, has_expires INTEGER)",
    )
    for host, cookie, encrypted, expires in rows:
        db.execute(
            "INSERT INTO cookies VALUES (?, ?, '', ?, '/', ?, ?)",
            (host, cookie, encrypted, expires, 1 if expires else 0),
        )
    db.commit()
    db.close()
    return root


def test_reads_the_dashboards_session_from_chrome(tmp_path: Path) -> None:
    root = _profile(
        tmp_path,
        [
            (HOST, "security_authentication", SESSION_V24, TOMORROW),
            (HOST, "security_authentication_saml1", SAML_V24, 0),
        ],
    )

    cookie = read_chrome_cookie(HOST, profiles=root, password=lambda: PASSWORD, now=NOW)

    assert cookie == (
        "security_authentication=Fe26.2**fake-session; security_authentication_saml1=saml-fake-1"
    )


def test_older_chrome_without_the_host_hash_prefix(tmp_path: Path) -> None:
    root = _profile(
        tmp_path,
        [(HOST, "security_authentication", SESSION_OLD, TOMORROW)],
        version=23,
    )

    cookie = read_chrome_cookie(HOST, profiles=root, password=lambda: PASSWORD, now=NOW)

    assert cookie == "security_authentication=Fe26.2**fake-session"


def test_other_hosts_and_expired_cookies_are_not_sent(tmp_path: Path) -> None:
    yesterday = _chrome_time(datetime(2026, 12, 10, tzinfo=UTC))
    root = _profile(
        tmp_path,
        [
            (HOST, "security_authentication", SESSION_V24, TOMORROW),
            (HOST, "security_authentication_saml1", SAML_V24, yesterday),
            ("other.example", "sid", SESSION_V24, TOMORROW),
            (".example", "tracker", SESSION_V24, TOMORROW),
        ],
    )

    cookie = read_chrome_cookie(HOST, profiles=root, password=lambda: PASSWORD, now=NOW)

    assert cookie == "security_authentication=Fe26.2**fake-session"


def test_the_session_is_found_in_another_chrome_profile(tmp_path: Path) -> None:
    _profile(tmp_path, [("other.example", "sid", SESSION_V24, TOMORROW)])
    _profile(
        tmp_path,
        [(HOST, "security_authentication", SESSION_V24, TOMORROW)],
        name="Profile 2",
    )

    cookie = read_chrome_cookie(HOST, profiles=tmp_path, password=lambda: PASSWORD, now=NOW)

    assert cookie == "security_authentication=Fe26.2**fake-session"


def test_no_session_in_chrome_names_the_host(tmp_path: Path) -> None:
    root = _profile(tmp_path, [("other.example", "sid", SESSION_V24, TOMORROW)])

    with pytest.raises(ChromeCookieError, match="no Chrome session for dashboards.example"):
        read_chrome_cookie(HOST, profiles=root, password=lambda: PASSWORD, now=NOW)


def test_keychain_refusal_is_a_chrome_error(tmp_path: Path) -> None:
    root = _profile(tmp_path, [(HOST, "security_authentication", SESSION_V24, TOMORROW)])

    def refused() -> str:
        raise ChromeCookieError("the Keychain did not give the Chrome Safe Storage password")

    with pytest.raises(ChromeCookieError, match="Keychain"):
        read_chrome_cookie(HOST, profiles=root, password=refused, now=NOW)
