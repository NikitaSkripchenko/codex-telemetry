from __future__ import annotations

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from codex_logger.otel_receiver import (
    _make_handler,
    normalize_otlp_logs_payload,
    write_jsonl,
)


def test_normalize_otlp_logs_payload_flattens_codex_log():
    records = normalize_otlp_logs_payload(
        _sample_otlp_payload(),
        received_at="2026-04-15T10:00:00.000Z",
    )

    assert records == [
        {
            "kind": "otel_log",
            "received_at": "2026-04-15T10:00:00.000Z",
            "timestamp": "2026-04-15T10:00:00.000Z",
            "observed_at": "2026-04-15T10:00:00.500Z",
            "severity_text": "INFO",
            "severity_number": 9,
            "event_name": "codex.sse_event",
            "body": {"event": "response.completed", "output_tokens": 7},
            "codex": {
                "service.name": "codex-cli",
                "service.version": "0.117.0",
                "codex.conversation_id": "conv-1",
                "codex.model": "gpt-5.4",
                "codex.output_tokens": 7,
            },
            "tokens": {
                "codex.output_tokens": 7,
                "output_tokens": 7,
            },
            "tool": {},
            "trace_id": "abc",
            "span_id": "def",
            "flags": 1,
            "resource": {
                "service.name": "codex-cli",
                "service.version": "0.117.0",
            },
            "scope": {
                "name": "codex",
                "version": "0.117.0",
                "attributes": {},
            },
            "attributes": {
                "event.name": "codex.sse_event",
                "codex.conversation_id": "conv-1",
                "codex.model": "gpt-5.4",
                "codex.output_tokens": 7,
            },
        }
    ]


def test_write_jsonl_appends_records(tmp_path):
    output_path = tmp_path / "codex-otel.jsonl"

    count = write_jsonl(output_path, [{"event_name": "codex.api_request"}])

    assert count == 1
    assert json.loads(output_path.read_text()) == {"event_name": "codex.api_request"}


def test_http_receiver_accepts_otlp_json_logs(tmp_path):
    output_path = tmp_path / "codex-otel.jsonl"
    handler = _make_handler(output_path=output_path, include_raw=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/v1/logs",
            data=json.dumps(_sample_otlp_payload()).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            response_payload = json.loads(response.read())
    finally:
        server.shutdown()
        thread.join(timeout=5)

    assert response_payload == {"partialSuccess": {}, "written": 1}
    assert json.loads(output_path.read_text().splitlines()[0])["event_name"] == "codex.sse_event"


def _sample_otlp_payload():
    return {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "codex-cli"}},
                        {"key": "service.version", "value": {"stringValue": "0.117.0"}},
                    ]
                },
                "scopeLogs": [
                    {
                        "scope": {
                            "name": "codex",
                            "version": "0.117.0",
                        },
                        "logRecords": [
                            {
                                "timeUnixNano": "1776247200000000000",
                                "observedTimeUnixNano": "1776247200500000000",
                                "severityText": "INFO",
                                "severityNumber": 9,
                                "traceId": "abc",
                                "spanId": "def",
                                "flags": 1,
                                "body": {
                                    "kvlistValue": {
                                        "values": [
                                            {
                                                "key": "event",
                                                "value": {"stringValue": "response.completed"},
                                            },
                                            {
                                                "key": "output_tokens",
                                                "value": {"intValue": "7"},
                                            },
                                        ]
                                    }
                                },
                                "attributes": [
                                    {
                                        "key": "event.name",
                                        "value": {"stringValue": "codex.sse_event"},
                                    },
                                    {
                                        "key": "codex.conversation_id",
                                        "value": {"stringValue": "conv-1"},
                                    },
                                    {"key": "codex.model", "value": {"stringValue": "gpt-5.4"}},
                                    {"key": "codex.output_tokens", "value": {"intValue": "7"}},
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
