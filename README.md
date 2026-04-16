# Codex Logger

Small Python observability toolkit for Codex native OpenTelemetry logs.

It does four things:

- `codex-logger-otel`: receives Codex OTLP/HTTP JSON logs and writes normalized JSONL.
- `codex-logger-report`: summarizes token and tool usage by project and conversation id.
- `codex-logger-dashboard`: generates a local HTML dashboard with filters and charts.
- `codex-logger-cleanup`: previews or deletes telemetry records for one project.

Codex already exposes prompts, token counts, and tool/runtime events through native OpenTelemetry. This project keeps only the local receiver and reporting layer around that source of truth.

## Install

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Configure Codex

Add this to `~/.codex/config.toml`:

```toml
[otel]
environment = "dev"
log_user_prompt = true
exporter = { otlp-http = { endpoint = "http://127.0.0.1:4318/v1/logs", protocol = "json" } }
```

Restart Codex after editing the config.

Set `log_user_prompt = false` if you want prompt metadata without raw prompt content.

## Receive Logs

Start the local OTLP/HTTP JSON receiver:

```bash
codex-logger-otel --log-dir "$HOME/.codex/codex-logger" --host 127.0.0.1 --port 4318
```

It writes normalized records to:

```text
~/.codex/codex-logger/codex-otel.jsonl
```

Watch incoming records:

```bash
tail -f "$HOME/.codex/codex-logger/codex-otel.jsonl"
```

Run with `--include-raw` if you also want each original OTLP `logRecord` embedded in the output line.

## Usage Reports

Summarize Codex usage by project and conversation id:

```bash
codex-logger-report
```

The report reads:

```text
~/.codex/codex-logger/codex-otel.jsonl
~/.codex/sessions
```

It joins OTEL records on `conversation.id` with Codex session metadata so each conversation is mapped back to its project directory. The text report includes total/input/output/reasoning/tool/cached token counts, tool-call counts, top tools, model, and first/last timestamps.

Useful options:

```bash
codex-logger-report --project codex-logger
codex-logger-report --log-dir "$HOME/.codex/codex-logger"
codex-logger-report --otel-log /Shared/codex-logger/codex-otel.jsonl
codex-logger-report --sessions-dir "$HOME/.codex/sessions"
codex-logger-report --json
```

## Dashboard

Generate and open a static dashboard:

```bash
codex-logger-dashboard --open
```

Default output:

```text
~/.codex/codex-logger/dashboard.html
```

The dashboard uses `~/.codex/session_index.jsonl` and `~/.codex/sessions` to label each conversation as `folder · thread title`. It embeds the current usage snapshot into the HTML file and loads Chart.js from the CDN for graphs.

Useful options:

```bash
codex-logger-dashboard --project codex-logger
codex-logger-dashboard --output ./dashboard.html
codex-logger-dashboard --otel-log /Shared/codex-logger/codex-otel.jsonl
codex-logger-dashboard --sessions-dir "$HOME/.codex/sessions"
codex-logger-dashboard --session-index "$HOME/.codex/session_index.jsonl"
```

## Cleanup Project Telemetry

Preview telemetry records that would be removed for a project:

```bash
codex-logger-cleanup --project codex-logger
```

Apply the cleanup after checking the matched project list:

```bash
codex-logger-cleanup --project codex-logger --apply
```

The cleanup command matches either the full project path or the folder basename used by the dashboard. It rewrites only the OTEL JSONL file and preserves unrelated projects, invalid JSONL lines, and session metadata. Every applied cleanup writes a timestamped backup next to the log before changing it.

Useful options:

```bash
codex-logger-cleanup --project /Users/me/Projects/codex-logger --apply
codex-logger-cleanup --project codex-logger --otel-log /Shared/codex-logger/codex-otel.jsonl
codex-logger-cleanup --project codex-logger --sessions-dir "$HOME/.codex/sessions"
codex-logger-cleanup --project codex-logger --session-index "$HOME/.codex/session_index.jsonl"
codex-logger-cleanup --project codex-logger --backup-dir "$HOME/.codex/codex-logger/backups" --apply
```

## Verify

```bash
python -m pytest
python -m ruff check .
```

## TODO 
1. Add support for Claude Code
2. Add support for Opencode
3. Harness project with Openspec