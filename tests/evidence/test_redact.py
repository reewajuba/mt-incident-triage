"""Seam: text a model will read -> the same text with secrets masked.

Shapes come from live pre-prod lines (2026-11-29); every value here is made up.
The access key id is AWS's documentation example. Emails stay: they are evidence
for "customer X did not get email Y" (owner, 29 Nov).
"""

from __future__ import annotations

import time

from triage.evidence.redact import redact

PRESIGNED = (
    "https://nextgencompanylogo.s3.us-east-1.amazonaws.com/export/b8ac91a0/report.xlsx"
    "?X-Amz-Algorithm=AWS4-HMAC-SHA256"
    "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20261129%2Fus-east-1%2Fs3%2Faws4_request"
    "&X-Amz-Date=20261129T153504Z&X-Amz-Expires=604800"
    "&X-Amz-Security-Token=IQoJb3JpZ2luX2VjEXAMPLETOKEN"
    "&X-Amz-Signature=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    "&X-Amz-SignedHeaders=host"
)


def test_a_presigned_url_keeps_where_it_points_but_loses_what_signs_it() -> None:
    line = f'{{"model":{{"downloadUrl":"{PRESIGNED}","emailSubject":"Your export is ready"}}}}'

    out = redact(line)

    assert "0123456789abcdef" not in out
    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert "IQoJb3JpZ2luX2VjEXAMPLETOKEN" not in out
    assert "nextgencompanylogo.s3.us-east-1.amazonaws.com/export/b8ac91a0/report.xlsx" in out
    assert "X-Amz-Expires=604800" in out
    assert '"emailSubject":"Your export is ready"' in out


def test_an_aws_access_key_id_is_masked_wherever_it_appears() -> None:
    line = (
        '{"level":50,"msg":"S3 upload failed",'
        '"error":"The AWS Access Key Id AKIAIOSFODNN7EXAMPLE does not exist",'
        '"session":"ASIAIOSFODNN7EXAMPLE"}'
    )

    out = redact(line)

    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert "ASIAIOSFODNN7EXAMPLE" not in out
    assert '"msg":"S3 upload failed"' in out


JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEiLCJleHAiOjE3OTk5OTk5OTl9.c2lnbmF0dXJlLWV4YW1wbGU"


def test_jwts_and_bearer_tokens_are_masked() -> None:
    lines = "\n".join(
        [
            f"GET https://nextgen-authorizer.monotype-pp.com/api/v1/authorize Bearer {JWT}",
            "Authorization: Bearer 8f2c1e9a7b6d5c4e3f2a1b0c9d8e7f6a",
            f'{{"msg":"token refreshed","idToken":"{JWT}"}}',
        ],
    )

    out = redact(lines)

    assert "eyJhbGciOiJSUzI1NiJ9" not in out
    assert "8f2c1e9a7b6d5c4e3f2a1b0c9d8e7f6a" not in out
    assert "GET https://nextgen-authorizer.monotype-pp.com/api/v1/authorize Bearer" in out
    assert '"msg":"token refreshed"' in out


def test_the_values_of_secret_fields_are_masked_in_every_log_format() -> None:
    lines = "\n".join(
        [
            '{"headers":{"cookie":"security_authentication=Fe26.2**abc","x-api-key":"k-123"}}',
            "  headers: { authorization: 'Basic dXNlcjpwYXNz', 'x-api-key': 'k-456' },",
            "Cookie: security_authentication=Fe26.2**def; security_authentication_saml1=ghi",
            "GET https://ums.monotype-pp.com/v1/users?api_key=k-789&page=2",
            '{"client_secret":"s-1","password":"p-1","tokenCount":5}',
        ],
    )

    out = redact(lines)

    for secret in ["Fe26.2**abc", "k-123", "dXNlcjpwYXNz", "k-456", "Fe26.2**def", "ghi", "k-789",
                   "s-1", "p-1"]:
        assert secret not in out, secret
    assert "page=2" in out
    assert '"tokenCount":5' in out


def test_a_value_cut_before_its_closing_quote_is_still_masked() -> None:
    # Output is cut to a width; a quoted secret can lose its closing quote.
    out = redact('{"msg":"login","password":"hunter2')

    assert "hunter2" not in out
    assert '"msg":"login"' in out


def test_a_secret_header_in_the_middle_of_a_rendered_row_is_masked() -> None:
    out = redact("15:35:04.973  emailer  info  Cookie: sid=abc123; theme=dark")

    assert "abc123" not in out
    assert out.startswith("15:35:04.973  emailer  info  Cookie: ")


def test_a_long_run_of_backslashes_does_not_stall_redaction() -> None:
    # Overlapping alternatives made this exponential (24 backslashes: 12 ms, 40: seconds).
    started = time.perf_counter()

    redact('"password":"' + "\\" * 40 + "x")

    assert time.perf_counter() - started < 0.5


def test_evidence_without_secrets_passes_unchanged() -> None:
    text = "\n".join(
        [
            "Timeline b7345d6b-382a-423e-bcd0-b574e731449a  ← asked",
            "  trace 788bbf4149021ae6742e4e8b7583f691 · 48 lines · resolver → notification",
            "  15:35:05.255  emailer       info  Message sent: 010001a227f21039-adae1583 "
            "template: enNotifExportReady toEmail: jane.doe@example.com  "
            "[telegraf-2026.11.29/uTz1J6IBzWZVN1s4PVRE]",
            "  15:35:04.588  notification  info  Dispatch engine message received  "
            "[mtf-authorizer-app-2026.11.29/JQjyJ6IBBSld0oy6NmvP]",
            '{"routingKey":"user.role.changed","templateKey":"en_notifByofLicenceWarning",'
            '"msg":"token refreshed for user",'
            '"x-correlation-id":"661e37f0-672b-437a-a09e-1856c2e1ee17"}',
        ],
    )

    assert redact(text) == text
