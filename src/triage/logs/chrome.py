"""Read the Dashboards session cookie from Chrome on macOS, so nobody copies it by hand.

Chrome keeps cookies in a SQLite file per profile, each value AES-128-CBC encrypted
with a key derived from the "Chrome Safe Storage" password in the macOS Keychain.
Only cookies set for one exact host are decrypted; their values are never logged
or put into an error message. The database is opened read-only, in place.
"""

from __future__ import annotations

import hashlib
import sqlite3
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

CHROME_PROFILES = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
# Chrome stores expiry as microseconds since 1601-01-01 UTC; 0 means a session cookie.
_EPOCH_1601 = datetime(1601, 1, 1, tzinfo=UTC)


class ChromeCookieError(RuntimeError):
    """Chrome has no usable session for the host, or its cookies cannot be read."""


def keychain_password() -> str:
    """The "Chrome Safe Storage" password from the macOS Keychain.

    macOS asks once whether this program may read it ("Always Allow" stops the prompt).

    @returns The password
    @raises ChromeCookieError - The Keychain refused, or this is not macOS
    """
    try:
        done = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-w", "-s", "Chrome Safe Storage"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ChromeCookieError(f"cannot ask the Keychain: {type(exc).__name__}") from None
    if done.returncode != 0 or not done.stdout.strip():
        raise ChromeCookieError("the Keychain did not give the Chrome Safe Storage password")
    return done.stdout.strip()


def _decrypt(encrypted: bytes, key: bytes, *, hashed: bool) -> str:
    cipher = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    plain = cipher.update(encrypted[3:]) + cipher.finalize()
    plain = plain[: -plain[-1]]  # PKCS#7 padding
    return (plain[32:] if hashed else plain).decode("utf-8")


def _session(path: Path, host: str, expiry: int) -> tuple[bool, list[tuple[str, bytes]]]:
    """(hashed values?, [(name, encrypted)]) for the host's live cookies in one profile."""
    db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        meta = db.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
        rows = db.execute(
            "SELECT name, encrypted_value FROM cookies"
            " WHERE host_key = ? AND (expires_utc = 0 OR expires_utc > ?) ORDER BY name",
            (host, expiry),
        ).fetchall()
    except sqlite3.Error as exc:
        raise ChromeCookieError(f"cannot read {path}: {exc}") from None
    finally:
        db.close()
    return (int(meta[0]) >= 24 if meta else False), rows


def read_chrome_cookie(
    host: str,
    *,
    profiles: Path = CHROME_PROFILES,
    password: Callable[[], str] = keychain_password,
    now: datetime | None = None,
) -> str:
    """The Cookie header value Chrome holds for `host`.

    @param host - Exact host name, e.g. the Dashboards load balancer
    @param profiles - Chrome's user-data folder
    @param password - Returns the "Chrome Safe Storage" password (asked only if a session exists)
    @param now - Current UTC time, to skip expired cookies
    @returns `name=value; name=value`, sorted by name
    @raises ChromeCookieError - No live session for the host, or it cannot be decrypted
    """
    now = now or datetime.now(UTC)
    expiry = int((now - _EPOCH_1601).total_seconds() * 1_000_000)
    # Default first, then "Profile 1", "Profile 2", ...: the first that has a session wins.
    dbs = [profiles / "Default" / "Cookies", *sorted(profiles.glob("Profile */Cookies"))]
    for path in dbs:
        if not path.is_file():
            continue
        hashed, rows = _session(path, host, expiry)
        if rows:
            key = hashlib.pbkdf2_hmac("sha1", password().encode(), b"saltysalt", 1003, 16)
            try:
                return "; ".join(f"{n}={_decrypt(enc, key, hashed=hashed)}" for n, enc in rows)
            except (ValueError, IndexError, UnicodeDecodeError):
                raise ChromeCookieError(f"cannot decrypt Chrome's cookies for {host}") from None
    raise ChromeCookieError(f"no Chrome session for {host}: open Dashboards in Chrome and log in")
