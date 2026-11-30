"""Seam: the log lines of one trace -> Timelines, one per correlation id, oldest first.

Lines are copied from one live pre-prod trace, 2026-11-29 (trace 788bbf41…): an
exportReportingFonts request (correlation id 44bd4be2…) and, 28 s later, its
exportCompleted event (correlation id b7345d6b…), across all four services.
"""

from __future__ import annotations

from triage.logs import ServiceMap
from triage.logs.render import LogLine
from triage.logs.timeline import build_timelines

TRACE = "788bbf4149021ae6742e4e8b7583f691"
REQUEST = "44bd4be2-704b-4410-b3f2-17974617dccd"
COMPLETED = "b7345d6b-382a-423e-bcd0-b574e731449a"


def _line(ts: str, service: str, message: str, ref: str = "") -> LogLine:
    return LogLine(
        timestamp=f"2026-11-29T{ts}Z",
        service=service,
        deployment="",
        pod="",
        message=message,
        ref=ref,
    )


def _pino(msg: str, correlation_id: str = "", level: int = 30) -> str:
    corr = f',"xCorrelationId":"{correlation_id}"' if correlation_id else ""
    return (
        f'{{"level":{level},"serviceName":"mt-events-resolver-service",'
        f'"trace_id":"{TRACE}"{corr},"msg":"{msg}"}}'
    )


def _inspect(message: str) -> str:
    return "\n".join(
        [
            "{",
            "  context: {",
            "    serviceName: 'mt-notification-service',",
            f"    correlationId: '{COMPLETED}',",
            "  },",
            "  level: 'info',",
            f"  message: '{message}',",
            f"  trace_id: '{TRACE}',",
            "}",
        ],
    )


def _emailer(message: str) -> str:
    return (
        f'{{"context":{{"ctx":{{"correlationId":"{COMPLETED}"}},"serviceName":"mtf-emailer"}},'
        f'"level":"info","message":"{message}","trace_id":"{TRACE}"}}'
    )


def test_the_lines_of_one_correlation_id_become_one_timeline_oldest_first() -> None:
    # Newest first, as a search returns them by default.
    lines = [
        _line("15:35:04.973", "emailer", _emailer(f"emailHandler for {COMPLETED}")),
        _line("15:35:04.656", "notification", _inspect("Dispatching email notification")),
        _line("15:35:04.588", "notification", _inspect("Dispatch engine message received")),
        _line("15:35:04.588", "resolver", _pino("Published enriched audit event", COMPLETED)),
    ]

    (timeline,) = build_timelines(lines, TRACE)

    assert timeline.trace_id == TRACE
    assert timeline.correlation_id == COMPLETED
    assert [(e.timestamp[11:23], e.service, e.headline, e.level) for e in timeline.entries] == [
        ("15:35:04.588", "resolver", "Published enriched audit event", "info"),
        ("15:35:04.588", "notification", "Dispatch engine message received", "info"),
        ("15:35:04.656", "notification", "Dispatching email notification", "info"),
        ("15:35:04.973", "emailer", f"emailHandler for {COMPLETED}", "info"),
    ]


def _mtconnect(message: str) -> str:
    return (
        '{"context":{"serviceName":"mtconnect-api"},"level":"info",'
        f'"message":"{message}","trace_id":"{TRACE}"}}'
    )


def test_a_request_and_its_completion_in_one_trace_are_two_timelines() -> None:
    lines = [
        _line("15:34:36.185", "mtconnect-api", _mtconnect("GQL request received")),
        _line(
            "15:34:36.254",
            "mtconnect-api",
            _mtconnect(f"Correlation id: {REQUEST} POST https://mt-batch-orchestration-service/"),
        ),
        _line("15:34:36.260", "resolver", _pino("Audit resolver event received", REQUEST, 20)),
        _line("15:35:04.588", "resolver", _pino("Published enriched audit event", COMPLETED)),
        _line("15:35:04.588", "notification", _inspect("Dispatch engine message received")),
        _line("15:35:04.649", "resolver", _pino("Slack success notification sent")),
    ]

    request, completed = build_timelines(lines, TRACE)

    assert request.correlation_id == REQUEST
    assert [(e.service, e.headline) for e in request.entries] == [
        ("mtconnect-api", "GQL request received"),
        ("mtconnect-api", f"Correlation id: {REQUEST} POST https://mt-batch-orchestration-service/"),
        ("resolver", "Audit resolver event received"),
    ]
    assert completed.correlation_id == COMPLETED
    assert [(e.service, e.headline) for e in completed.entries] == [
        ("resolver", "Published enriched audit event"),
        ("notification", "Dispatch engine message received"),
        ("resolver", "Slack success notification sent"),
    ]


def test_each_line_that_proves_a_hop_is_labelled_with_it() -> None:
    # The log lines each Hop is read from were checked in the services' source, 2026-11-29.
    sent = "Message sent: 010001a227f21039-adae1583 template: enNotifExportReady toEmails: "
    lines = [
        _line("15:35:04.421", "resolver", _pino("Audit resolver event received", COMPLETED, 20)),
        _line("15:35:04.588", "resolver", _pino("Published enriched audit event", COMPLETED)),
        _line("15:35:04.588", "notification", _inspect("Dispatch engine message received")),
        _line("15:35:04.642", "notification", _inspect("Preference gate applied")),
        _line("15:35:04.662", "notification", _inspect("Email dispatched to MTF emailer exchange")),
        _line("15:35:04.698", "notification", _inspect("Beacon signal request succeeded")),
        _line("15:35:05.255", "emailer", _emailer(sent + "jane.doe@example.com")),
    ]

    (timeline,) = build_timelines(lines, TRACE, ServiceMap.load())

    assert [e.hop for e in timeline.entries] == [
        "RAW_PUBLISHED",
        "ENRICHED",
        "DISPATCH_INBOUND",
        "",
        "EMAIL_PUBLISHED",
        "BEACON_SENT",
        "EMAIL_SENT",
    ]
    assert timeline.hops == [
        "RAW_PUBLISHED",
        "ENRICHED",
        "DISPATCH_INBOUND",
        "EMAIL_PUBLISHED",
        "BEACON_SENT",
        "EMAIL_SENT",
    ]


def test_a_timeline_knows_its_operation_from_the_resolver_lines() -> None:
    received = (
        f'{{"level":20,"serviceName":"mt-events-resolver-service","trace_id":"{TRACE}",'
        f'"eventId":"01M8KZ37YZ0V8DYCXG0QAZR5D4","xCorrelationId":"{REQUEST}",'
        '"sourceService":"mtconnect-api","sourceOperation":"exportReportingFonts",'
        '"operationState":"success","msg":"Audit resolver event received"}'
    )
    lines = [
        _line("15:34:36.185", "mtconnect-api", _mtconnect("GQL request received")),
        _line("15:34:36.254", "mtconnect-api", _mtconnect(f"Correlation id: {REQUEST} POST")),
        _line("15:34:36.260", "resolver", received),
    ]

    (timeline,) = build_timelines(lines, TRACE)

    assert timeline.operation == "exportReportingFonts"


def test_the_emailer_receiving_an_email_proves_it_was_published() -> None:
    received = "Message recieved on queue: mtf_email_consumer:email Message:{}"  # as logged

    (timeline,) = build_timelines([_line("23:55:12.286", "emailer", _emailer(received))], TRACE,
                                  ServiceMap.load())

    assert timeline.hops == ["EMAIL_PUBLISHED"]


def test_a_timeline_knows_the_email_template_the_emailer_names() -> None:
    missing = "Template missing for templateKey: en_notifByofLicenceWarning with no fallback"
    sent = "Message sent: 010001a227f21039 template: enNotifExportReady toEmails: "

    (failed,) = build_timelines([_line("23:55:12.290", "emailer", _emailer(missing))], TRACE)
    (delivered,) = build_timelines([_line("15:35:05.255", "emailer", _emailer(sent))], TRACE)

    assert failed.template == "notifByofLicenceWarning"
    assert delivered.template == "notifExportReady"


def test_a_timeline_knows_the_triggers_the_notification_service_names() -> None:
    # Shape of 84a83a94…, 29 Nov: trigger B-2 in a util.inspect event.
    failed = _inspect("Beacon signal request failed").replace(
        "    serviceName: 'mt-notification-service',",
        "    serviceName: 'mt-notification-service',\n    triggerCode: 'B-2',",
    )

    (timeline,) = build_timelines([_line("06:00:02.101", "notification", failed)], TRACE)

    assert timeline.triggers == ["B-2"]


def _with_trigger(message: str, code: str = "B-2") -> str:
    return _inspect(message).replace(
        "    serviceName: 'mt-notification-service',",
        f"    serviceName: 'mt-notification-service',\n    triggerCode: '{code}',",
    )


def test_the_first_notification_line_naming_a_trigger_proves_dispatch_inbound() -> None:
    # Shape of 84a83a94…, 29 Nov: pre-prod's scheduled run logs no "Dispatch engine
    # message received"; a trigger code exists only once the message was routed.
    dispatching = _with_trigger("Dispatching in-app notification via beacon")
    succeeded = _with_trigger("Beacon signal request succeeded")
    failed = _with_trigger("Failed to deliver in-app notification after retries")
    lines = [
        _line("06:00:02.101", "notification", dispatching),
        _line("06:00:02.140", "notification", succeeded),
        _line("06:00:02.300", "notification", failed),
    ]

    (timeline,) = build_timelines(lines, TRACE, ServiceMap.load())

    assert [e.hop for e in timeline.entries] == ["DISPATCH_INBOUND", "BEACON_SENT", ""]


def test_a_trigger_code_adds_no_hop_when_dispatch_inbound_was_logged() -> None:
    lines = [
        _line("06:00:02.100", "notification", _inspect("Dispatch engine message received")),
        _line("06:00:02.101", "notification", _with_trigger("Dispatching in-app notification")),
    ]

    (timeline,) = build_timelines(lines, TRACE, ServiceMap.load())

    assert [e.hop for e in timeline.entries] == ["DISPATCH_INBOUND", ""]


def test_the_resolver_publishing_a_scheduled_event_proves_it_was_enriched() -> None:
    published = _pino("Published schedular operation notification event", COMPLETED)  # as logged

    (timeline,) = build_timelines([_line("06:00:01.900", "resolver", published)], TRACE,
                                  ServiceMap.load())

    assert timeline.hops == ["ENRICHED"]


def test_each_entry_points_at_its_document_in_the_log_store() -> None:
    ref = "telegraf-2026.11.29/kX3c-5MBb2bC9V1f0aQe"
    line = _line("15:35:04.973", "emailer", _emailer("Preparing email"), ref=ref)

    (timeline,) = build_timelines([line], TRACE)

    assert timeline.entries[0].ref == ref
