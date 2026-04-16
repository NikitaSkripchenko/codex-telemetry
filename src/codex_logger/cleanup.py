from __future__ import annotations

import argparse
import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .otel_receiver import DEFAULT_LOG_DIR, DEFAULT_OUTPUT_NAME
from .report import (
    DEFAULT_SESSION_INDEX,
    DEFAULT_SESSIONS_DIR,
    UNKNOWN_PROJECT,
    load_session_metadata,
    project_for_record,
)


@dataclass(frozen=True)
class CleanupResult:
    otel_log: str
    project_query: str
    applied: bool
    removed_records: int
    kept_records: int
    invalid_lines: int
    matched_projects: tuple[str, ...]
    backup_path: str | None = None


def cleanup_project_records(
    *,
    otel_log: Path,
    sessions_dir: Path,
    project_query: str,
    session_index: Path | None = None,
    backup_dir: Path | None = None,
    apply_changes: bool = False,
) -> CleanupResult:
    query = project_query.strip()
    if not query:
        raise ValueError("--project must not be empty")

    otel_log = otel_log.expanduser()
    sessions_dir = sessions_dir.expanduser()
    session_index = session_index.expanduser() if session_index is not None else None
    backup_dir = backup_dir.expanduser() if backup_dir is not None else None

    if not otel_log.exists():
        raise FileNotFoundError(f"OTEL log does not exist: {otel_log}")

    session_map = load_session_metadata(sessions_dir, session_index=session_index)
    kept_lines: list[str] = []
    matched_projects: set[str] = set()
    removed_records = 0
    kept_records = 0
    invalid_lines = 0

    with otel_log.open(encoding="utf-8") as file:
        for line in file:
            record = _parse_json_object(line)
            if record is None:
                if line.strip():
                    invalid_lines += 1
                kept_lines.append(line)
                continue

            project = project_for_record(record, session_map)
            if _project_matches(project, query):
                removed_records += 1
                matched_projects.add(project)
                continue

            kept_records += 1
            kept_lines.append(line)

    backup_path: Path | None = None
    if apply_changes and removed_records:
        backup_path = _next_backup_path(otel_log, backup_dir)
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(otel_log, backup_path)
        _replace_file(otel_log, kept_lines)

    return CleanupResult(
        otel_log=str(otel_log),
        project_query=query,
        applied=apply_changes,
        removed_records=removed_records,
        kept_records=kept_records,
        invalid_lines=invalid_lines,
        matched_projects=tuple(sorted(matched_projects)),
        backup_path=str(backup_path) if backup_path is not None else None,
    )


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    result = cleanup_project_records(
        otel_log=_resolve_otel_log(args),
        sessions_dir=args.sessions_dir,
        session_index=args.session_index,
        project_query=args.project,
        backup_dir=args.backup_dir,
        apply_changes=args.apply,
    )
    print(_format_result(result))


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Preview or delete Codex OTEL JSONL records for one project.",
    )
    parser.add_argument(
        "--project",
        required=True,
        help="Project folder name or full project path to remove from the OTEL log.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Rewrite the OTEL log. Without this flag, only prints a dry run.",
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
        "--backup-dir",
        type=Path,
        default=None,
        help="Directory for backups. Defaults to the OTEL log directory.",
    )
    return parser.parse_args(argv)


def _resolve_otel_log(args: argparse.Namespace) -> Path:
    if args.otel_log is not None:
        return args.otel_log.expanduser()
    log_dir = args.log_dir or Path(os.environ.get("CODEX_LOGGER_DIR", DEFAULT_LOG_DIR))
    return log_dir.expanduser() / DEFAULT_OUTPUT_NAME


def _format_result(result: CleanupResult) -> str:
    action = "Deleted" if result.applied else "Dry run"
    verb = "removed" if result.applied else "would remove"
    lines = [
        f"{action}: {verb} {result.removed_records} telemetry records",
        f"OTEL log: {result.otel_log}",
        f"Project query: {result.project_query}",
        f"Kept valid records: {result.kept_records}",
    ]
    if result.invalid_lines:
        lines.append(f"Preserved invalid JSONL lines: {result.invalid_lines}")
    if result.matched_projects:
        lines.append("Matched projects:")
        lines.extend(f"  - {project}" for project in result.matched_projects)
    else:
        lines.append("Matched projects: none")
    if result.backup_path is not None:
        lines.append(f"Backup: {result.backup_path}")
    if not result.applied and result.removed_records:
        lines.append("Run again with --apply to rewrite the log.")
    if result.applied and not result.removed_records:
        lines.append("No matching records found; no backup was written.")
    return "\n".join(lines)


def _parse_json_object(line: str) -> dict[str, Any] | None:
    stripped = line.strip()
    if not stripped:
        return None
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _project_matches(project: str, query: str) -> bool:
    normalized_query = _normalize_match_value(query)
    if not normalized_query:
        return False
    return any(
        _normalize_match_value(candidate) == normalized_query
        for candidate in _project_match_candidates(project)
    )


def _project_match_candidates(project: str) -> set[str]:
    candidates = {project}
    if project != UNKNOWN_PROJECT:
        folder = Path(project).name
        if folder:
            candidates.add(folder)
    return candidates


def _normalize_match_value(value: str) -> str:
    return value.strip().rstrip("/").casefold()


def _next_backup_path(otel_log: Path, backup_dir: Path | None) -> Path:
    directory = backup_dir or otel_log.parent
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    candidate = directory / f"{otel_log.name}.bak-{timestamp}"
    suffix = 1
    while candidate.exists():
        candidate = directory / f"{otel_log.name}.bak-{timestamp}-{suffix}"
        suffix += 1
    return candidate


def _replace_file(path: Path, lines: list[str]) -> None:
    temp_path = path.with_name(f".{path.name}.tmp")
    try:
        temp_path.write_text("".join(lines), encoding="utf-8")
        temp_path.replace(path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


if __name__ == "__main__":
    main()
