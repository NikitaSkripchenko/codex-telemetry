from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .otel_receiver import DEFAULT_LOG_DIR, DEFAULT_OUTPUT_NAME

DEFAULT_SESSIONS_DIR = "~/.codex/sessions"
DEFAULT_SESSION_INDEX = "~/.codex/session_index.jsonl"
UNKNOWN_CONVERSATION = "(unknown conversation)"
UNKNOWN_PROJECT = "(unknown project)"

SESSION_ID_PATTERN = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SessionMetadata:
    conversation_id: str
    cwd: str | None
    path: str
    created_at: str | None = None
    model: str | None = None
    provider: str | None = None
    thread_name: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class SessionIndexEntry:
    conversation_id: str
    thread_name: str | None = None
    updated_at: str | None = None


@dataclass
class ConversationUsage:
    conversation_id: str
    project: str
    project_folder: str | None = None
    thread_name: str | None = None
    events: int = 0
    tool_calls: int = 0
    tokens: Counter[str] = field(default_factory=Counter)
    tools: Counter[str] = field(default_factory=Counter)
    models: Counter[str] = field(default_factory=Counter)
    first_seen: str | None = None
    last_seen: str | None = None

    @property
    def total_tokens(self) -> int:
        return int(self.tokens.get("total", 0))

    @property
    def short_id(self) -> str:
        if self.conversation_id == UNKNOWN_CONVERSATION:
            return UNKNOWN_CONVERSATION
        return self.conversation_id[:8]

    @property
    def label(self) -> str:
        if self.project_folder and self.thread_name:
            return f"{self.project_folder} · {self.thread_name}"
        if self.project_folder:
            return self.project_folder
        if self.thread_name:
            return self.thread_name
        return self.short_id


@dataclass
class ProjectUsage:
    project: str
    conversations: dict[str, ConversationUsage] = field(default_factory=dict)

    @property
    def events(self) -> int:
        return sum(conversation.events for conversation in self.conversations.values())

    @property
    def tool_calls(self) -> int:
        return sum(conversation.tool_calls for conversation in self.conversations.values())

    @property
    def tokens(self) -> Counter[str]:
        totals: Counter[str] = Counter()
        for conversation in self.conversations.values():
            totals.update(conversation.tokens)
        return totals

    @property
    def tools(self) -> Counter[str]:
        totals: Counter[str] = Counter()
        for conversation in self.conversations.values():
            totals.update(conversation.tools)
        return totals


@dataclass
class UsageReport:
    otel_log: str
    sessions_dir: str
    session_index: str | None
    projects: dict[str, ProjectUsage]
    unmapped_conversations: set[str] = field(default_factory=set)
    invalid_lines: int = 0


def build_usage_report(
    *,
    otel_log: Path,
    sessions_dir: Path,
    session_index: Path | None = None,
    project_filter: str | None = None,
) -> UsageReport:
    otel_log = otel_log.expanduser()
    sessions_dir = sessions_dir.expanduser()
    if session_index is not None:
        session_index = session_index.expanduser()
    session_map = load_session_metadata(sessions_dir, session_index=session_index)
    projects: dict[str, ProjectUsage] = {}
    unmapped_conversations: set[str] = set()
    invalid_lines = 0

    for record in _iter_jsonl(otel_log):
        if record is None:
            invalid_lines += 1
            continue

        conversation_id = conversation_id_for_record(record)
        metadata = session_map.get(conversation_id)
        project = project_for_record(record, session_map)
        if metadata is None and conversation_id != UNKNOWN_CONVERSATION:
            unmapped_conversations.add(conversation_id)
        if project_filter and project_filter.lower() not in project.lower():
            continue

        project_usage = projects.setdefault(project, ProjectUsage(project=project))
        conversation = project_usage.conversations.setdefault(
            conversation_id,
            ConversationUsage(
                conversation_id=conversation_id,
                project=project,
                project_folder=_project_folder(project),
                thread_name=metadata.thread_name if metadata else None,
            ),
        )
        _add_record(conversation, record)

    return UsageReport(
        otel_log=str(otel_log),
        sessions_dir=str(sessions_dir),
        session_index=str(session_index) if session_index is not None else None,
        projects=dict(sorted(projects.items())),
        unmapped_conversations=unmapped_conversations,
        invalid_lines=invalid_lines,
    )


def conversation_id_for_record(record: dict[str, Any]) -> str:
    return _conversation_id(record) or UNKNOWN_CONVERSATION


def project_for_record(
    record: dict[str, Any],
    session_map: dict[str, SessionMetadata],
) -> str:
    conversation_id = conversation_id_for_record(record)
    metadata = session_map.get(conversation_id)
    return _project_path(record) or (metadata.cwd if metadata else None) or UNKNOWN_PROJECT


def load_session_metadata(
    sessions_dir: Path,
    *,
    session_index: Path | None = None,
) -> dict[str, SessionMetadata]:
    sessions_dir = sessions_dir.expanduser()
    index_entries = load_session_index(session_index) if session_index is not None else {}

    metadata_by_id: dict[str, SessionMetadata] = {}
    if sessions_dir.exists():
        for path in sorted(sessions_dir.rglob("*.jsonl")):
            metadata = _read_session_metadata(path)
            if metadata is not None:
                metadata_by_id[metadata.conversation_id] = metadata

    for conversation_id, index_entry in index_entries.items():
        metadata = metadata_by_id.get(conversation_id)
        if metadata is None:
            metadata_by_id[conversation_id] = SessionMetadata(
                conversation_id=conversation_id,
                cwd=None,
                path="",
                thread_name=index_entry.thread_name,
                updated_at=index_entry.updated_at,
            )
            continue
        metadata_by_id[conversation_id] = replace(
            metadata,
            thread_name=index_entry.thread_name or metadata.thread_name,
            updated_at=index_entry.updated_at or metadata.updated_at,
        )
    return metadata_by_id


def load_session_index(session_index: Path | None) -> dict[str, SessionIndexEntry]:
    if session_index is None:
        return {}
    session_index = session_index.expanduser()
    if not session_index.exists():
        return {}

    entries: dict[str, SessionIndexEntry] = {}
    with session_index.open(encoding="utf-8") as file:
        for line in file:
            value = _parse_json_line(line)
            if not isinstance(value, dict):
                continue
            conversation_id = _text(value.get("id"))
            if conversation_id is None:
                continue
            candidate = SessionIndexEntry(
                conversation_id=conversation_id,
                thread_name=_text(value.get("thread_name")),
                updated_at=_text(value.get("updated_at")),
            )
            current = entries.get(conversation_id)
            if current is None or _is_newer(candidate.updated_at, current.updated_at):
                entries[conversation_id] = candidate
    return entries


def format_text_report(report: UsageReport, *, limit: int = 50) -> str:
    lines = [
        "Codex usage report",
        f"OTEL log: {report.otel_log}",
        f"Sessions: {report.sessions_dir}",
        "",
    ]
    if not report.projects:
        lines.append("No OTEL records found for the selected scope.")
        return "\n".join(lines)

    totals = _report_totals(report)
    lines.extend(
        [
            _metric_line(
                "Total",
                conversations=sum(
                    len(project.conversations)
                    for project in report.projects.values()
                ),
                events=totals["events"],
                tool_calls=totals["tool_calls"],
                tokens=totals["tokens"],
            ),
            "",
        ]
    )

    for project in sorted(
        report.projects.values(),
        key=lambda value: (value.tokens.get("total", 0), value.events),
        reverse=True,
    ):
        lines.append(f"Project: {project.project}")
        lines.append(
            _metric_line(
                "  Usage",
                conversations=len(project.conversations),
                events=project.events,
                tool_calls=project.tool_calls,
                tokens=project.tokens,
            )
        )

        conversation_rows = []
        for conversation in sorted(
            project.conversations.values(),
            key=lambda value: (value.total_tokens, value.events),
            reverse=True,
        )[:limit]:
            conversation_rows.append(
                [
                    conversation.conversation_id,
                    str(conversation.events),
                    str(conversation.tool_calls),
                    str(conversation.tokens.get("total", 0)),
                    str(conversation.tokens.get("input", 0)),
                    str(conversation.tokens.get("output", 0)),
                    str(conversation.tokens.get("reasoning", 0)),
                    str(conversation.tokens.get("tool", 0)),
                    str(conversation.tokens.get("cached", 0)),
                    _top_label(conversation.models),
                    conversation.first_seen or "-",
                    conversation.last_seen or "-",
                ]
            )

        lines.extend(
            _indent(
                _table(
                    [
                        "conversation.id",
                        "events",
                        "tools",
                        "total",
                        "input",
                        "output",
                        "reasoning",
                        "tool tok",
                        "cached",
                        "model",
                        "first",
                        "last",
                    ],
                    conversation_rows,
                ),
                "  ",
            )
        )

        if project.tools:
            tool_rows = [
                [tool, str(count)]
                for tool, count in project.tools.most_common(10)
            ]
            lines.append("  Top tools:")
            lines.extend(_indent(_table(["tool", "calls"], tool_rows), "    "))
        lines.append("")

    if report.unmapped_conversations:
        lines.append(
            "Unmapped conversations: "
            f"{len(report.unmapped_conversations)} missing from {report.sessions_dir}"
        )
    if report.invalid_lines:
        lines.append(f"Skipped invalid JSONL lines: {report.invalid_lines}")

    return "\n".join(lines).rstrip()


def report_to_dict(report: UsageReport) -> dict[str, Any]:
    return {
        "otel_log": report.otel_log,
        "sessions_dir": report.sessions_dir,
        "session_index": report.session_index,
        "invalid_lines": report.invalid_lines,
        "unmapped_conversations": sorted(report.unmapped_conversations),
        "projects": [
            {
                "project": project.project,
                "project_folder": _project_folder(project.project),
                "events": project.events,
                "tool_calls": project.tool_calls,
                "tokens": dict(project.tokens),
                "tools": dict(project.tools),
                "conversations": [
                    {
                        "conversation_id": conversation.conversation_id,
                        "short_conversation_id": conversation.short_id,
                        "label": conversation.label,
                        "project_folder": conversation.project_folder,
                        "thread_name": conversation.thread_name,
                        "events": conversation.events,
                        "tool_calls": conversation.tool_calls,
                        "tokens": dict(conversation.tokens),
                        "tools": dict(conversation.tools),
                        "models": dict(conversation.models),
                        "first_seen": conversation.first_seen,
                        "last_seen": conversation.last_seen,
                    }
                    for conversation in sorted(
                        project.conversations.values(),
                        key=lambda value: value.conversation_id,
                    )
                ],
            }
            for project in sorted(report.projects.values(), key=lambda value: value.project)
        ],
    }


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    report = build_usage_report(
        otel_log=_resolve_otel_log(args),
        sessions_dir=args.sessions_dir,
        session_index=args.session_index,
        project_filter=args.project,
    )
    if args.json:
        print(json.dumps(report_to_dict(report), indent=2, sort_keys=True))
        return
    print(format_text_report(report, limit=args.limit))


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Summarize Codex OTEL JSONL usage by project and conversation id.",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="Directory containing codex-otel.jsonl.",
    )
    parser.add_argument(
        "--otel-log",
        type=Path,
        default=None,
        help="Specific codex-otel.jsonl path.",
    )
    parser.add_argument(
        "--sessions-dir",
        type=Path,
        default=Path(DEFAULT_SESSIONS_DIR),
        help="Codex sessions directory used to map conversation ids to project cwd.",
    )
    parser.add_argument(
        "--session-index",
        type=Path,
        default=Path(DEFAULT_SESSION_INDEX),
        help="Codex session index JSONL used to map conversation ids to thread names.",
    )
    parser.add_argument(
        "--project",
        default=None,
        help="Only include projects containing this text.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum conversations displayed per project.",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    return parser.parse_args(argv)


def _resolve_otel_log(args: argparse.Namespace) -> Path:
    if args.otel_log is not None:
        return args.otel_log.expanduser()
    log_dir = args.log_dir or Path(os.environ.get("CODEX_LOGGER_DIR", DEFAULT_LOG_DIR))
    return log_dir.expanduser() / DEFAULT_OUTPUT_NAME


def _read_session_metadata(path: Path) -> SessionMetadata | None:
    fallback_id = _session_id_from_path(path)
    try:
        with path.open(encoding="utf-8") as file:
            for line in file:
                value = _parse_json_line(line)
                if not isinstance(value, dict) or value.get("type") != "session_meta":
                    continue
                payload = value.get("payload")
                if not isinstance(payload, dict):
                    continue
                conversation_id = _text(payload.get("id")) or fallback_id
                if conversation_id is None:
                    return None
                return SessionMetadata(
                    conversation_id=conversation_id,
                    cwd=_text(payload.get("cwd")),
                    path=str(path),
                    created_at=_text(payload.get("timestamp") or value.get("timestamp")),
                    model=_text(payload.get("model") or payload.get("slug")),
                    provider=_text(payload.get("model_provider") or payload.get("provider")),
                )
    except OSError:
        return None
    if fallback_id is None:
        return None
    return SessionMetadata(conversation_id=fallback_id, cwd=None, path=str(path))


def _session_id_from_path(path: Path) -> str | None:
    match = SESSION_ID_PATTERN.search(path.name)
    if match is None:
        return None
    return match.group(1)


def _iter_jsonl(path: Path) -> Any:
    if not path.exists():
        return
    with path.open(encoding="utf-8") as file:
        for line in file:
            stripped = line.strip()
            if not stripped:
                continue
            yield _parse_json_line(stripped)


def _parse_json_line(line: str) -> Any:
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return None


def _is_newer(candidate: str | None, current: str | None) -> bool:
    if candidate is None:
        return False
    if current is None:
        return True
    return candidate > current


def _add_record(conversation: ConversationUsage, record: dict[str, Any]) -> None:
    conversation.events += 1
    timestamp = _record_timestamp(record)
    if timestamp is not None:
        if conversation.first_seen is None or timestamp < conversation.first_seen:
            conversation.first_seen = timestamp
        if conversation.last_seen is None or timestamp > conversation.last_seen:
            conversation.last_seen = timestamp

    conversation.tokens.update(_record_tokens(record))
    tool_name = _tool_name(record)
    if tool_name is not None:
        conversation.tool_calls += 1
        conversation.tools[tool_name] += 1

    model = _record_model(record)
    if model is not None:
        conversation.models[model] += 1


def _conversation_id(record: dict[str, Any]) -> str | None:
    return _first_text(
        record,
        [
            "conversation.id",
            "conversation_id",
            "codex.conversation_id",
            "codex.session_id",
            "session_id",
        ],
    )


def _project_path(record: dict[str, Any]) -> str | None:
    return _first_text(
        record,
        [
            "cwd",
            "project",
            "project_path",
            "workspace",
            "workspace_path",
            "codex.cwd",
            "codex.project",
            "codex.project_path",
        ],
    )


def _record_timestamp(record: dict[str, Any]) -> str | None:
    for key in ("timestamp", "observed_at", "received_at"):
        value = record.get(key)
        if _usable_timestamp(value):
            return value
    return _first_text(record, ["event.timestamp", "timestamp"])


def _usable_timestamp(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and not value.startswith("1970-01-01")


def _record_model(record: dict[str, Any]) -> str | None:
    return _first_text(
        record,
        [
            "model",
            "codex.model",
            "gen_ai.request.model",
            "openai.model",
            "slug",
        ],
    )


def _tool_name(record: dict[str, Any]) -> str | None:
    tool_name = _first_text(
        record,
        [
            "tool_name",
            "tool.name",
            "codex.tool_name",
            "mcp.tool_name",
            "command",
        ],
    )
    server_name = _first_text(record, ["mcp_server", "mcp.server", "server_name"])
    if tool_name and server_name:
        return f"{server_name}.{tool_name}"
    if tool_name:
        return tool_name

    event_name = record.get("event_name")
    if isinstance(event_name, str) and "tool" in event_name.lower():
        return event_name
    return None


def _record_tokens(record: dict[str, Any]) -> Counter[str]:
    token_fields = record.get("tokens")
    if not isinstance(token_fields, dict) or not token_fields:
        token_fields = _merged_sources(record)

    per_record: dict[str, int] = {}
    explicit_total = 0
    for key, value in token_fields.items():
        number = _int_value(value)
        if number is None:
            continue
        category = _token_category(str(key))
        if category is None:
            continue
        if category == "total":
            explicit_total = max(explicit_total, number)
            continue
        per_record[category] = max(per_record.get(category, 0), number)

    total = explicit_total or (
        per_record.get("input", 0)
        + per_record.get("output", 0)
        + per_record.get("reasoning", 0)
        + per_record.get("tool", 0)
    )
    if total:
        per_record["total"] = total
    return Counter(per_record)


def _token_category(key: str) -> str | None:
    normalized = key.lower().replace(".", "_").replace("-", "_")
    if "token" not in normalized:
        return None
    if "cached" in normalized or "cache" in normalized:
        return "cached"
    if "reasoning" in normalized:
        return "reasoning"
    if "tool" in normalized:
        return "tool"
    if "input" in normalized or "prompt" in normalized:
        return "input"
    if "output" in normalized or "completion" in normalized:
        return "output"
    if "total" in normalized:
        return "total"
    return None


def _first_text(record: dict[str, Any], keys: list[str]) -> str | None:
    sources = _merged_sources(record)
    for key in keys:
        value = sources.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _merged_sources(record: dict[str, Any]) -> dict[str, Any]:
    sources: dict[str, Any] = {}
    for source_name in ("resource", "attributes", "codex", "tool"):
        source = record.get(source_name)
        if isinstance(source, dict):
            sources.update(source)
    body = record.get("body")
    if isinstance(body, dict):
        sources.update(body)
    sources.update(record)
    return sources


def _report_totals(report: UsageReport) -> dict[str, Any]:
    tokens: Counter[str] = Counter()
    events = 0
    tool_calls = 0
    for project in report.projects.values():
        tokens.update(project.tokens)
        events += project.events
        tool_calls += project.tool_calls
    return {"tokens": tokens, "events": events, "tool_calls": tool_calls}


def _metric_line(
    label: str,
    *,
    conversations: int,
    events: int,
    tool_calls: int,
    tokens: Counter[str],
) -> str:
    return (
        f"{label}: conversations={conversations} events={events} tools={tool_calls} "
        f"tokens(total={tokens.get('total', 0)} input={tokens.get('input', 0)} "
        f"output={tokens.get('output', 0)} reasoning={tokens.get('reasoning', 0)} "
        f"tool={tokens.get('tool', 0)} cached={tokens.get('cached', 0)})"
    )


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return ["(none)"]
    widths = [
        max(len(header), *(len(row[index]) for row in rows))
        for index, header in enumerate(headers)
    ]
    output = [
        "  ".join(header.ljust(widths[index]) for index, header in enumerate(headers)),
        "  ".join("-" * width for width in widths),
    ]
    for row in rows:
        output.append("  ".join(value.ljust(widths[index]) for index, value in enumerate(row)))
    return output


def _indent(lines: list[str], prefix: str) -> list[str]:
    return [f"{prefix}{line}" for line in lines]


def _top_label(counter: Counter[str]) -> str:
    if not counter:
        return "-"
    return counter.most_common(1)[0][0]


def _project_folder(project: str) -> str | None:
    if not project or project == UNKNOWN_PROJECT:
        return None
    name = Path(project).name
    return name or project


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _int_value(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


if __name__ == "__main__":
    main()
