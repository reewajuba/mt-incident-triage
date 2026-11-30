"""Seam: Timelines + catalog -> the Timeline page (render_page, chain_states).

The page is read in a browser, so log text must stay text and secrets masked; its
chain must say what find_gap says.
"""

from __future__ import annotations

from datetime import UTC, datetime

from tests.diagnosis.test_gap import (
    BEACON,
    CATALOG,
    ENRICHED,
    EXPORT_COMPLETED,
    INBOUND,
    PUBLISHED,
    RAW,
    SENT,
    _timeline,
)
from triage.diagnosis.gap import expected_chain, find_gap
from triage.diagnosis.page import chain_states, render_page

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlLXZhbHVl"


def test_a_log_line_holding_markup_or_a_token_is_shown_as_text_and_masked() -> None:
    timeline = _timeline(
        RAW,
        ("emailer", "", f"<script>alert(1)</script> to a@b.com Authorization: Bearer {JWT}"),
    )

    html = render_page([timeline], CATALOG, now=datetime(2026, 11, 30, tzinfo=UTC))

    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert JWT not in html
    assert "a@b.com" in html


def test_each_expected_hop_is_marked_as_find_gap_sees_it() -> None:
    # Mid-chain trace: no RAW_PUBLISHED or DISPATCH_INBOUND line, email published
    # but not sent, in-app not reached.
    timeline = _timeline(ENRICHED, PUBLISHED)
    chain = expected_chain(EXPORT_COMPLETED)

    rows = chain_states(timeline, chain, find_gap(timeline, chain))

    assert rows == [
        ("trunk", [("RAW_PUBLISHED", "implied"), ("ENRICHED", "reached"),
                   ("DISPATCH_INBOUND", "implied")]),
        ("email", [("EMAIL_PUBLISHED", "reached"), ("EMAIL_SENT", "gap")]),
        ("in_app", [("BEACON_SENT", "gap")]),
    ]


def test_hops_after_a_trunk_gap_are_not_reached() -> None:
    timeline = _timeline(RAW)
    chain = expected_chain(EXPORT_COMPLETED)

    rows = chain_states(timeline, chain, find_gap(timeline, chain))

    assert rows == [
        ("trunk", [("RAW_PUBLISHED", "reached"), ("ENRICHED", "gap"),
                   ("DISPATCH_INBOUND", "unreached")]),
        ("email", [("EMAIL_PUBLISHED", "unreached"), ("EMAIL_SENT", "unreached")]),
        ("in_app", [("BEACON_SENT", "unreached")]),
    ]


def test_a_finished_timeline_says_no_gap() -> None:
    timeline = _timeline(RAW, ENRICHED, INBOUND, PUBLISHED, BEACON, SENT)

    html = render_page([timeline], CATALOG)

    assert "No Gap: every expected Hop was observed." in html
    assert "<b>Gap:" not in html
