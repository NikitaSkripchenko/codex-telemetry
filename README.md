# Codex Logger

Small Python observability toolkit for Codex native OpenTelemetry logs.

It does two things:

- `codex-logger-otel`: receives Codex OTLP/HTTP JSON logs and writes normalized JSONL.
- `codex-logger-report`: summarizes token and tool usage by project and conversation id.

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

## Verify

```bash
python -m pytest
python -m ruff check .
```
