from __future__ import annotations

import json
import re

from codex_logger.dashboard import (
    CHART_JS_CDN,
    build_dashboard_payload,
    default_output_path,
    main,
    render_dashboard_html,
    write_dashboard,
)


def test_dashboard_html_contains_data_charts_and_filters(tmp_path):
    report_data = {
        "otel_log": "/tmp/codex-otel.jsonl",
        "sessions_dir": "/tmp/sessions",
        "session_index": "/tmp/session_index.jsonl",
        "invalid_lines": 0,
        "unmapped_conversations": [],
        "projects": [
            {
                "project": "/repo/codex-logger",
                "project_folder": "codex-logger",
                "events": 2,
                "tool_calls": 1,
                "tokens": {"total": 40, "input": 30, "output": 10},
                "tools": {"exec_command": 1},
                "conversations": [
                    {
                        "conversation_id": "conv-1",
                        "short_conversation_id": "conv-1",
                        "label": "codex-logger · Build </script><img dashboard",
                        "project_folder": "codex-logger",
                        "thread_name": "Build </script><img dashboard",
                        "events": 2,
                        "tool_calls": 1,
                        "tokens": {"total": 40, "input": 30, "output": 10},
                        "tools": {"exec_command": 1},
                        "models": {"gpt-5.4": 2},
                        "first_seen": "2026-04-16T10:00:00Z",
                        "last_seen": "2026-04-16T10:01:00Z",
                    }
                ],
            }
        ],
    }

    payload = build_dashboard_payload(report_data)
    html = render_dashboard_html(payload)
    output = write_dashboard(tmp_path / "dashboard.html", payload)
    embedded_data = _embedded_json(html)

    assert output.exists()
    assert CHART_JS_CDN in html
    assert 'class="project-filter"' in html
    assert 'id="projectOptions"' in html
    assert "function selectedProjects()" in html
    assert "projects.length > 0" in html
    assert 'id="modelFilter"' in html
    assert 'id="toolFilter"' in html
    assert 'id="projectTokensChart"' in html
    assert 'id="tokenHistogramChart"' in html
    assert 'id="topConversationsChart"' in html
    assert 'id="scatterChart"' in html
    assert 'id="toolsChart"' in html
    assert "</script><img" not in html
    assert embedded_data["conversations"][0]["thread_name"] == "Build </script><img dashboard"


def test_dashboard_project_filter_limits_embedded_data(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    sessions_dir = tmp_path / "sessions"
    session_index = tmp_path / "session_index.jsonl"
    output = tmp_path / "dashboard.html"
    _write_session(sessions_dir, "conv-keep", "/repo/keep-project")
    _write_session(sessions_dir, "conv-drop", "/repo/drop-project")
    _write_jsonl(
        session_index,
        [
            {"id": "conv-keep", "thread_name": "Keep me"},
            {"id": "conv-drop", "thread_name": "Drop me"},
        ],
    )
    _write_jsonl(
        otel_log,
        [
            {
                "timestamp": "2026-04-16T10:00:00Z",
                "attributes": {"conversation.id": "conv-keep", "input_token_count": 10},
                "tokens": {"input_token_count": 10},
            },
            {
                "timestamp": "2026-04-16T10:01:00Z",
                "attributes": {"conversation.id": "conv-drop", "input_token_count": 20},
                "tokens": {"input_token_count": 20},
            },
        ],
    )

    main(
        [
            "--otel-log",
            str(otel_log),
            "--sessions-dir",
            str(sessions_dir),
            "--session-index",
            str(session_index),
            "--project",
            "keep",
            "--output",
            str(output),
        ]
    )
    embedded_data = _embedded_json(output.read_text(encoding="utf-8"))

    assert [item["conversation_id"] for item in embedded_data["conversations"]] == ["conv-keep"]
    assert embedded_data["conversations"][0]["label"] == "keep-project · Keep me"


def test_default_dashboard_output_uses_codex_logger_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_LOGGER_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    assert default_output_path() == tmp_path / ".codex" / "codex-logger" / "dashboard.html"

    monkeypatch.setenv("CODEX_LOGGER_DIR", str(tmp_path / "shared"))

    assert default_output_path() == tmp_path / "shared" / "dashboard.html"


def _embedded_json(html: str):
    match = re.search(
        r'<script id="dashboard-data" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert match is not None
    return json.loads(match.group(1))


def _write_session(sessions_dir, conversation_id: str, cwd: str) -> None:
    path = sessions_dir / f"rollout-2026-04-16T10-00-00-{conversation_id}.jsonl"
    _write_jsonl(
        path,
        [
            {
                "type": "session_meta",
                "payload": {
                    "id": conversation_id,
                    "cwd": cwd,
                },
            }
        ],
    )


def _write_jsonl(path, records) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record, sort_keys=True) + "\n" for record in records),
        encoding="utf-8",
    )
