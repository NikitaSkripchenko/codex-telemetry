from __future__ import annotations

import argparse
import json
import os
import threading
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

DEFAULT_LOG_DIR = "~/.codex/codex-logger"
DEFAULT_OUTPUT_NAME = "codex-otel.jsonl"
_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def normalize_otlp_logs_payload(
    payload: dict[str, Any],
    *,
    include_raw: bool = False,
    received_at: str | None = None,
) -> list[dict[str, Any]]:
    received_at = received_at or _utc_now()
    records: list[dict[str, Any]] = []

    for resource_log in _list(payload.get("resourceLogs")):
        resource = _attributes_to_dict(_dig(resource_log, "resource", "attributes"))
        for scope_log in _list(resource_log.get("scopeLogs")):
            scope = _scope_to_dict(scope_log.get("scope"))
            for log_record in _list(scope_log.get("logRecords")):
                attributes = _attributes_to_dict(log_record.get("attributes"))
                body = _decode_otel_value(log_record.get("body"))
                normalized = {
                    "kind": "otel_log",
                    "received_at": received_at,
                    "timestamp": _unix_nano_to_iso(log_record.get("timeUnixNano")),
                    "observed_at": _unix_nano_to_iso(log_record.get("observedTimeUnixNano")),
                    "severity_text": log_record.get("severityText"),
                    "severity_number": _maybe_int(log_record.get("severityNumber")),
                    "event_name": _event_name(attributes, body),
                    "body": body,
                    "codex": _codex_fields(attributes, resource),
                    "tokens": _token_fields(attributes, body),
                    "tool": _tool_fields(attributes, body),
                    "trace_id": log_record.get("traceId"),
                    "span_id": log_record.get("spanId"),
                    "flags": _maybe_int(log_record.get("flags")),
                    "resource": resource,
                    "scope": scope,
                    "attributes": attributes,
                }
                if include_raw:
                    normalized["raw"] = log_record
                records.append(normalized)
    return records


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> int:
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    records = list(records)
    if not records:
        return 0

    with _file_lock(path):
        with path.open("a", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
    return len(records)


def serve(
    *,
    host: str,
    port: int,
    output_path: Path,
    include_raw: bool = False,
) -> None:
    handler = _make_handler(output_path=output_path, include_raw=include_raw)
    server = ThreadingHTTPServer((host, port), handler)
    print(f"codex-logger-otel listening on http://{host}:{port}/v1/logs")
    print(f"writing normalized JSONL to {output_path.expanduser()}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("codex-logger-otel stopped")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    output_path = _resolve_output_path(args)
    serve(
        host=args.host,
        port=args.port,
        output_path=output_path,
        include_raw=args.include_raw,
    )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Receive Codex OTLP/HTTP JSON logs and write normalized JSONL.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind.")
    parser.add_argument("--port", type=int, default=4318, help="OTLP HTTP receiver port.")
    parser.add_argument("--log-dir", type=Path, default=None, help="Shared output directory.")
    parser.add_argument("--output", type=Path, default=None, help="Specific JSONL output path.")
    parser.add_argument(
        "--include-raw",
        action="store_true",
        help="Include raw OTLP logRecord payloads in each normalized line.",
    )
    return parser.parse_args(argv)


def _resolve_output_path(args: argparse.Namespace) -> Path:
    if args.output is not None:
        return args.output.expanduser()
    log_dir = args.log_dir or Path(os.environ.get("CODEX_LOGGER_DIR", DEFAULT_LOG_DIR))
    return log_dir.expanduser() / DEFAULT_OUTPUT_NAME


def _make_handler(
    *,
    output_path: Path,
    include_raw: bool,
) -> type[BaseHTTPRequestHandler]:
    class OtlpHandler(BaseHTTPRequestHandler):
        server_version = "codex-logger-otel/0.1"

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"ok": True})
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if self.path != "/v1/logs":
                self._send_json(404, {"error": "unsupported_endpoint"})
                return

            try:
                body = self.rfile.read(_content_length(self.headers.get("Content-Length")))
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError("OTLP payload must be a JSON object")
                records = normalize_otlp_logs_payload(payload, include_raw=include_raw)
                written = write_jsonl(output_path, records)
            except (json.JSONDecodeError, ValueError) as exc:
                self._send_json(400, {"error": str(exc)})
                return

            self._send_json(200, {"partialSuccess": {}, "written": written})

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    return OtlpHandler


def _content_length(value: str | None) -> int:
    if value is None:
        return 0
    try:
        return max(0, int(value))
    except ValueError as exc:
        raise ValueError("Content-Length must be an integer") from exc


def _attributes_to_dict(attributes: Any) -> dict[str, Any]:
    decoded: dict[str, Any] = {}
    for attribute in _list(attributes):
        if not isinstance(attribute, dict):
            continue
        key = attribute.get("key")
        if isinstance(key, str):
            decoded[key] = _decode_otel_value(attribute.get("value"))
    return decoded


def _scope_to_dict(scope: Any) -> dict[str, Any]:
    if not isinstance(scope, dict):
        return {}
    return {
        "name": scope.get("name"),
        "version": scope.get("version"),
        "attributes": _attributes_to_dict(scope.get("attributes")),
    }


def _decode_otel_value(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    if "stringValue" in value:
        return value["stringValue"]
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "intValue" in value:
        return _maybe_int(value["intValue"])
    if "doubleValue" in value:
        return _maybe_float(value["doubleValue"])
    if "bytesValue" in value:
        return value["bytesValue"]
    if "arrayValue" in value:
        return [
            _decode_otel_value(item)
            for item in _list(_dig(value, "arrayValue", "values"))
        ]
    if "kvlistValue" in value:
        return _attributes_to_dict(_dig(value, "kvlistValue", "values"))
    return value


def _event_name(attributes: dict[str, Any], body: Any) -> str | None:
    for key in ("event.name", "name", "codex.event", "codex.event_name"):
        value = attributes.get(key)
        if isinstance(value, str) and value:
            return value
    if isinstance(body, str) and body.startswith("codex."):
        return body
    if isinstance(body, dict):
        value = body.get("event") or body.get("event_name") or body.get("name")
        if isinstance(value, str) and value:
            return value
    return None


def _codex_fields(attributes: dict[str, Any], resource: dict[str, Any]) -> dict[str, Any]:
    interesting_prefixes = ("codex.", "openai.", "gen_ai.")
    fields = {
        key: value
        for key, value in {**resource, **attributes}.items()
        if key.startswith(interesting_prefixes)
    }
    for key in (
        "conversation_id",
        "session_id",
        "model",
        "provider",
        "environment",
        "app.version",
        "service.name",
        "service.version",
    ):
        value = attributes.get(key) or resource.get(key)
        if value is not None:
            fields[key] = value
    return fields


def _token_fields(attributes: dict[str, Any], body: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in attributes.items():
        lowered = key.lower()
        if "token" in lowered:
            fields[key] = value
    if isinstance(body, dict):
        for key, value in body.items():
            if "token" in str(key).lower():
                fields[str(key)] = value
    return fields


def _tool_fields(attributes: dict[str, Any], body: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in attributes.items():
        lowered = key.lower()
        if "tool" in lowered or lowered in {"command", "exit_code"}:
            fields[key] = value
    if isinstance(body, dict):
        for key, value in body.items():
            lowered = str(key).lower()
            if "tool" in lowered or lowered in {"command", "exit_code"}:
                fields[str(key)] = value
    return fields


def _unix_nano_to_iso(value: Any) -> str | None:
    if value is None:
        return None
    try:
        nanoseconds = int(value)
    except (TypeError, ValueError):
        return None
    seconds = nanoseconds / 1_000_000_000
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds").replace(
        "+00:00",
        "Z",
    )


def _maybe_int(value: Any) -> int | Any:
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _maybe_float(value: Any) -> float | Any:
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dig(value: Any, *keys: str) -> Any:
    current = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@contextmanager
def _file_lock(path: Path) -> Any:
    lock_path = path.with_name(f".{path.name}.lock")
    with _thread_lock(path):
        lock_path.touch(exist_ok=True)
        with lock_path.open("r+", encoding="utf-8") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _thread_lock(path: Path) -> threading.Lock:
    resolved = path.resolve()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(resolved)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[resolved] = lock
        return lock


if __name__ == "__main__":
    main()
