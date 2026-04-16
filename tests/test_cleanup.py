from __future__ import annotations

import json
from pathlib import Path

from codex_logger.cleanup import cleanup_project_records


def test_cleanup_project_records_dry_run_does_not_rewrite_log(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    sessions_dir = tmp_path / "sessions"
    _write_session(sessions_dir, "conv-alpha", "/repo/alpha")
    _write_session(sessions_dir, "conv-beta", "/repo/beta")
    _write_jsonl(
        otel_log,
        [
            _record("conv-alpha", 10),
            _record("conv-beta", 20),
        ],
    )
    original = otel_log.read_text(encoding="utf-8")

    result = cleanup_project_records(
        otel_log=otel_log,
        sessions_dir=sessions_dir,
        project_query="alpha",
    )

    assert result.applied is False
    assert result.removed_records == 1
    assert result.kept_records == 1
    assert result.matched_projects == ("/repo/alpha",)
    assert result.backup_path is None
    assert otel_log.read_text(encoding="utf-8") == original


def test_cleanup_project_records_apply_creates_backup_and_preserves_other_lines(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    backup_dir = tmp_path / "backups"
    sessions_dir = tmp_path / "sessions"
    _write_session(sessions_dir, "conv-alpha", "/repo/alpha")
    _write_session(sessions_dir, "conv-beta", "/repo/beta")
    _write_jsonl(
        otel_log,
        [
            _record("conv-alpha", 10),
            _record("conv-alpha", 11),
            _record("conv-beta", 20),
        ],
    )
    with otel_log.open("a", encoding="utf-8") as file:
        file.write("not-json\n")
    original = otel_log.read_text(encoding="utf-8")

    result = cleanup_project_records(
        otel_log=otel_log,
        sessions_dir=sessions_dir,
        project_query="/repo/alpha",
        backup_dir=backup_dir,
        apply_changes=True,
    )

    assert result.applied is True
    assert result.removed_records == 2
    assert result.kept_records == 1
    assert result.invalid_lines == 1
    assert result.backup_path is not None
    backup_path = Path(result.backup_path)
    assert backup_path.parent == backup_dir
    assert backup_path.read_text(encoding="utf-8") == original

    rewritten = otel_log.read_text(encoding="utf-8")
    assert "conv-alpha" not in rewritten
    assert "conv-beta" in rewritten
    assert "not-json\n" in rewritten


def test_cleanup_project_records_no_match_apply_does_not_write_backup(tmp_path):
    otel_log = tmp_path / "codex-otel.jsonl"
    sessions_dir = tmp_path / "sessions"
    backup_dir = tmp_path / "backups"
    _write_session(sessions_dir, "conv-alpha", "/repo/alpha")
    _write_jsonl(otel_log, [_record("conv-alpha", 10)])
    original = otel_log.read_text(encoding="utf-8")

    result = cleanup_project_records(
        otel_log=otel_log,
        sessions_dir=sessions_dir,
        project_query="missing",
        backup_dir=backup_dir,
        apply_changes=True,
    )

    assert result.removed_records == 0
    assert result.backup_path is None
    assert not backup_dir.exists()
    assert otel_log.read_text(encoding="utf-8") == original


def _record(conversation_id: str, input_tokens: int) -> dict:
    return {
        "timestamp": "2026-04-16T10:00:00Z",
        "attributes": {
            "conversation.id": conversation_id,
            "input_token_count": input_tokens,
        },
        "tokens": {"input_token_count": input_tokens},
    }


def _write_session(sessions_dir: Path, conversation_id: str, cwd: str) -> None:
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


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record, sort_keys=True) + "\n" for record in records),
        encoding="utf-8",
    )
