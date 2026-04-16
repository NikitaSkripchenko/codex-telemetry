from __future__ import annotations

import json

from codex_logger.report import (
    build_usage_report,
    format_text_report,
    load_session_metadata,
    report_to_dict,
)


def test_report_maps_conversation_ids_to_project_paths(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    sessions_dir = tmp_path / "sessions"
    session_path = sessions_dir / "2026" / "04" / "15" / (
        "rollout-2026-04-15T10-00-00-019d9097-e332-7871-8cd2-30eccce8ac3d.jsonl"
    )
    session_path.parent.mkdir(parents=True)
    _write_jsonl(
        session_path,
        [
            {
                "type": "session_meta",
                "timestamp": "2026-04-15T10:00:00.000Z",
                "payload": {
                    "id": "019d9097-e332-7871-8cd2-30eccce8ac3d",
                    "cwd": "/repo/codex-logger",
                    "model": "gpt-5.4",
                    "model_provider": "openai",
                },
            }
        ],
    )
    _write_jsonl(
        otel_log,
        [
            {
                "event_name": "codex.websocket_event",
                "timestamp": "2026-04-15T10:01:00.000Z",
                "attributes": {
                    "conversation.id": "019d9097-e332-7871-8cd2-30eccce8ac3d",
                    "slug": "gpt-5.4",
                    "output_token_count": 10,
                    "tool_name": "exec_command",
                },
                "tokens": {
                    "output_token_count": 10,
                    "output_tokens": 10,
                },
                "tool": {"tool_name": "exec_command"},
            },
            {
                "event_name": "codex.websocket_event",
                "timestamp": "2026-04-15T10:02:00.000Z",
                "attributes": {
                    "conversation.id": "019d9097-e332-7871-8cd2-30eccce8ac3d",
                    "input_token_count": 30,
                    "cached_token_count": 5,
                },
                "tokens": {
                    "input_token_count": 30,
                    "cached_token_count": 5,
                },
            },
        ],
    )

    report = build_usage_report(otel_log=otel_log, sessions_dir=sessions_dir)
    project = report.projects["/repo/codex-logger"]
    conversation = project.conversations["019d9097-e332-7871-8cd2-30eccce8ac3d"]

    assert conversation.events == 2
    assert conversation.tool_calls == 1
    assert conversation.tokens["output"] == 10
    assert conversation.tokens["input"] == 30
    assert conversation.tokens["cached"] == 5
    assert conversation.tokens["total"] == 40
    assert conversation.tools["exec_command"] == 1

    text = format_text_report(report)
    assert "Project: /repo/codex-logger" in text
    assert "019d9097-e332-7871-8cd2-30eccce8ac3d" in text
    assert "tokens(total=40 input=30 output=10" in text


def test_report_json_output_keeps_project_and_conversation_breakdown(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    sessions_dir = tmp_path / "sessions"
    _write_jsonl(
        otel_log,
        [
            {
                "event_name": "codex.websocket_event",
                "timestamp": "2026-04-15T10:01:00.000Z",
                "attributes": {
                    "conversation.id": "conv-1",
                    "cwd": "/repo/direct-project",
                    "reasoning_token_count": 7,
                },
                "tokens": {"reasoning_token_count": 7},
            }
        ],
    )

    report = build_usage_report(otel_log=otel_log, sessions_dir=sessions_dir)
    payload = report_to_dict(report)

    assert payload["projects"][0]["project"] == "/repo/direct-project"
    assert payload["projects"][0]["tokens"]["reasoning"] == 7
    assert payload["projects"][0]["conversations"][0]["conversation_id"] == "conv-1"
    assert payload["projects"][0]["conversations"][0]["label"] == "direct-project"


def test_session_index_enriches_conversation_labels(tmp_path):
    sessions_dir = tmp_path / "sessions"
    session_index = tmp_path / "session_index.jsonl"
    session_path = sessions_dir / "2026" / "04" / "16" / (
        "rollout-2026-04-16T10-00-00-019d9097-e332-7871-8cd2-30eccce8ac3d.jsonl"
    )
    _write_jsonl(
        session_path,
        [
            {
                "type": "session_meta",
                "payload": {
                    "id": "019d9097-e332-7871-8cd2-30eccce8ac3d",
                    "cwd": "/repo/codex-logger",
                },
            }
        ],
    )
    _write_jsonl(
        session_index,
        [
            {
                "id": "019d9097-e332-7871-8cd2-30eccce8ac3d",
                "thread_name": "Build dashboard",
                "updated_at": "2026-04-16T10:00:00Z",
            }
        ],
    )
    metadata = load_session_metadata(sessions_dir, session_index=session_index)

    item = metadata["019d9097-e332-7871-8cd2-30eccce8ac3d"]
    assert item.cwd == "/repo/codex-logger"
    assert item.thread_name == "Build dashboard"

    otel_log = tmp_path / "codex-otel.jsonl"
    _write_jsonl(
        otel_log,
        [
            {
                "timestamp": "2026-04-16T10:01:00Z",
                "attributes": {
                    "conversation.id": "019d9097-e332-7871-8cd2-30eccce8ac3d",
                    "input_token_count": 1,
                },
                "tokens": {"input_token_count": 1},
            }
        ],
    )
    report = build_usage_report(
        otel_log=otel_log,
        sessions_dir=sessions_dir,
        session_index=session_index,
    )
    conversation = report_to_dict(report)["projects"][0]["conversations"][0]

    assert conversation["project_folder"] == "codex-logger"
    assert conversation["thread_name"] == "Build dashboard"
    assert conversation["label"] == "codex-logger · Build dashboard"
    assert conversation["short_conversation_id"] == "019d9097"


def test_fallback_label_uses_short_id_when_folder_and_title_are_missing(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    _write_jsonl(
        otel_log,
        [
            {
                "timestamp": "2026-04-16T10:01:00Z",
                "attributes": {"conversation.id": "conv-1", "input_token_count": 1},
                "tokens": {"input_token_count": 1},
            }
        ],
    )

    report = build_usage_report(otel_log=otel_log, sessions_dir=tmp_path / "missing")
    conversation = report_to_dict(report)["projects"][0]["conversations"][0]

    assert conversation["project_folder"] is None
    assert conversation["thread_name"] is None
    assert conversation["label"] == "conv-1"


def _write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record, sort_keys=True) + "\n" for record in records),
        encoding="utf-8",
    )
