from __future__ import annotations

import argparse
import json
import os
import webbrowser
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .otel_receiver import DEFAULT_LOG_DIR, DEFAULT_OUTPUT_NAME
from .report import (
    DEFAULT_SESSION_INDEX,
    DEFAULT_SESSIONS_DIR,
    build_usage_report,
    report_to_dict,
)

DEFAULT_DASHBOARD_NAME = "dashboard.html"
CHART_JS_CDN = "https://cdn.jsdelivr.net/npm/chart.js"


def build_dashboard_payload(report_data: dict[str, Any]) -> dict[str, Any]:
    projects = _list(report_data.get("projects"))
    conversations = _flatten_conversations(projects)
    return {
        "generated_at": _utc_now(),
        "otel_log": report_data.get("otel_log"),
        "sessions_dir": report_data.get("sessions_dir"),
        "session_index": report_data.get("session_index"),
        "invalid_lines": report_data.get("invalid_lines", 0),
        "unmapped_conversations": report_data.get("unmapped_conversations", []),
        "summary": _summary(projects, conversations),
        "projects": projects,
        "conversations": conversations,
    }


def write_dashboard(path: Path, payload: dict[str, Any]) -> Path:
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_dashboard_html(payload), encoding="utf-8")
    return path


def render_dashboard_html(payload: dict[str, Any]) -> str:
    return HTML_TEMPLATE.replace("__DASHBOARD_DATA__", _safe_json(payload))


def default_output_path() -> Path:
    log_dir = Path(os.environ.get("CODEX_LOGGER_DIR", DEFAULT_LOG_DIR)).expanduser()
    return log_dir / DEFAULT_DASHBOARD_NAME


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    report = build_usage_report(
        otel_log=_resolve_otel_log(args),
        sessions_dir=args.sessions_dir,
        session_index=args.session_index,
        project_filter=args.project,
    )
    payload = build_dashboard_payload(report_to_dict(report))
    output_path = write_dashboard(_resolve_output_path(args), payload)
    print(f"wrote dashboard to {output_path}")
    if args.open:
        webbrowser.open(output_path.resolve().as_uri())


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a static HTML dashboard for Codex OTEL usage.",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="Directory with codex-otel.jsonl.",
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
    parser.add_argument("--output", type=Path, default=None, help="Dashboard HTML output path.")
    parser.add_argument("--open", action="store_true", help="Open the generated dashboard.")
    return parser.parse_args(argv)


def _resolve_otel_log(args: argparse.Namespace) -> Path:
    if args.otel_log is not None:
        return args.otel_log.expanduser()
    log_dir = args.log_dir or Path(os.environ.get("CODEX_LOGGER_DIR", DEFAULT_LOG_DIR))
    return log_dir.expanduser() / DEFAULT_OUTPUT_NAME


def _resolve_output_path(args: argparse.Namespace) -> Path:
    if args.output is not None:
        return args.output.expanduser()
    return default_output_path()


def _flatten_conversations(projects: list[Any]) -> list[dict[str, Any]]:
    conversations: list[dict[str, Any]] = []
    for project in projects:
        if not isinstance(project, dict):
            continue
        project_path = str(project.get("project") or "")
        project_folder = str(project.get("project_folder") or Path(project_path).name)
        for raw_conversation in _list(project.get("conversations")):
            if not isinstance(raw_conversation, dict):
                continue
            conversation = dict(raw_conversation)
            conversation["project"] = project_path
            conversation["project_folder"] = (
                conversation.get("project_folder") or project_folder or project_path
            )
            conversation["model"] = _top_key(conversation.get("models"))
            conversation["top_tools"] = _top_items(conversation.get("tools"), limit=3)
            conversations.append(conversation)
    conversations.sort(
        key=lambda item: (
            _int(_dict(item.get("tokens")).get("total")),
            _int(item.get("events")),
        ),
        reverse=True,
    )
    return conversations


def _summary(projects: list[Any], conversations: list[dict[str, Any]]) -> dict[str, Any]:
    tokens: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    for project in projects:
        if not isinstance(project, dict):
            continue
        tokens.update(_counter(project.get("tokens")))
        tools.update(_counter(project.get("tools")))
    return {
        "projects": len(projects),
        "conversations": len(conversations),
        "events": sum(_int(conversation.get("events")) for conversation in conversations),
        "tool_calls": sum(_int(conversation.get("tool_calls")) for conversation in conversations),
        "tokens": dict(tokens),
        "tools": dict(tools),
    }


def _safe_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return (
        encoded.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _counter(value: Any) -> Counter[str]:
    return Counter(
        {
            str(key): _int(raw_value)
            for key, raw_value in _dict(value).items()
            if _int(raw_value) != 0
        }
    )


def _top_items(value: Any, *, limit: int) -> list[dict[str, Any]]:
    return [
        {"name": name, "count": count}
        for name, count in _counter(value).most_common(limit)
    ]


def _top_key(value: Any) -> str:
    common = _counter(value).most_common(1)
    if not common:
        return "-"
    return common[0][0]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Codex Usage Dashboard</title>
  <style>
    :root {
      --bg: #f7f8f5;
      --panel: #ffffff;
      --ink: #171717;
      --muted: #626262;
      --line: #d7ddd2;
      --green: #0f766e;
      --blue: #2563eb;
      --red: #dc2626;
      --gold: #b7791f;
      --violet: #7c3aed;
      --shadow: 0 12px 34px rgba(23, 23, 23, 0.08);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
        "Segoe UI", sans-serif;
      letter-spacing: 0;
    }
    main {
      width: min(1480px, calc(100vw - 32px));
      margin: 0 auto;
      padding: 28px 0 48px;
    }
    header {
      display: flex;
      justify-content: space-between;
      gap: 24px;
      align-items: flex-end;
      margin-bottom: 22px;
    }
    h1 {
      margin: 0;
      font-size: clamp(30px, 4vw, 46px);
      line-height: 1.02;
      letter-spacing: 0;
    }
    .subtitle {
      margin: 10px 0 0;
      color: var(--muted);
      max-width: 760px;
      line-height: 1.5;
    }
    .meta {
      color: var(--muted);
      font-size: 13px;
      text-align: right;
      line-height: 1.6;
    }
    .filters,
    .summary,
    .charts,
    .table-wrap {
      margin-top: 18px;
    }
    .filters {
      display: grid;
      grid-template-columns: minmax(220px, 1.3fr) repeat(5, minmax(140px, 1fr)) auto;
      gap: 10px;
      align-items: end;
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 14px;
      box-shadow: var(--shadow);
    }
    label {
      display: grid;
      gap: 6px;
      font-size: 12px;
      color: var(--muted);
      font-weight: 700;
      text-transform: uppercase;
    }
    input,
    select,
    button {
      width: 100%;
      min-height: 40px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      color: var(--ink);
      padding: 9px 10px;
      font: inherit;
      letter-spacing: 0;
    }
    .project-filter {
      position: relative;
      display: grid;
      gap: 6px;
    }
    .project-filter > span {
      font-size: 12px;
      color: var(--muted);
      font-weight: 700;
      text-transform: uppercase;
    }
    .project-filter summary {
      list-style: none;
      min-height: 40px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
      color: var(--ink);
      padding: 9px 10px;
      cursor: pointer;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .project-filter summary::-webkit-details-marker {
      display: none;
    }
    .project-filter[open] summary {
      border-color: var(--blue);
    }
    .project-options {
      position: absolute;
      z-index: 5;
      top: calc(100% + 4px);
      left: 0;
      right: 0;
      max-height: 280px;
      overflow: auto;
      background: #fff;
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow);
      padding: 8px;
    }
    .project-option {
      display: flex;
      align-items: center;
      gap: 8px;
      min-height: 34px;
      padding: 6px 8px;
      color: var(--ink);
      font-size: 14px;
      font-weight: 600;
      text-transform: none;
    }
    .project-option input {
      width: auto;
      min-height: 0;
      padding: 0;
    }
    button {
      cursor: pointer;
      background: var(--ink);
      color: #fff;
      border-color: var(--ink);
      font-weight: 700;
    }
    .summary {
      display: grid;
      grid-template-columns: repeat(8, minmax(120px, 1fr));
      gap: 10px;
    }
    .metric,
    .chart-card,
    .table-wrap {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow);
    }
    .metric {
      padding: 14px;
      min-height: 92px;
    }
    .metric span {
      display: block;
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
    }
    .metric strong {
      display: block;
      margin-top: 10px;
      font-size: clamp(20px, 2vw, 30px);
      overflow-wrap: anywhere;
    }
    .charts {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
    }
    .chart-card {
      min-height: 360px;
      padding: 16px;
    }
    .chart-card h2 {
      margin: 0 0 12px;
      font-size: 17px;
      letter-spacing: 0;
    }
    .chart-card canvas {
      width: 100%;
      min-height: 290px;
    }
    .table-wrap {
      overflow: auto;
    }
    .table-head {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: center;
      padding: 16px;
      border-bottom: 1px solid var(--line);
    }
    .table-head h2 {
      margin: 0;
      font-size: 18px;
    }
    table {
      width: 100%;
      min-width: 1180px;
      border-collapse: collapse;
      font-size: 14px;
    }
    th,
    td {
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
      text-align: left;
      vertical-align: top;
    }
    th {
      color: var(--muted);
      font-size: 12px;
      text-transform: uppercase;
      white-space: nowrap;
    }
    td.num,
    th.num {
      text-align: right;
      font-variant-numeric: tabular-nums;
    }
    .label-main {
      font-weight: 800;
      max-width: 320px;
      overflow-wrap: anywhere;
    }
    .path,
    .id {
      color: var(--muted);
      font-size: 12px;
      overflow-wrap: anywhere;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      border-radius: 8px;
      background: #eef7f4;
      color: var(--green);
      padding: 2px 8px;
      margin: 0 4px 4px 0;
      font-size: 12px;
      font-weight: 700;
    }
    .empty,
    .warning {
      margin-top: 14px;
      color: var(--muted);
      background: #fff8e6;
      border: 1px solid #f1c46d;
      border-radius: 8px;
      padding: 12px 14px;
    }
    @media (max-width: 1100px) {
      header { display: block; }
      .meta { text-align: left; margin-top: 14px; }
      .filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .charts { grid-template-columns: 1fr; }
    }
    @media (max-width: 640px) {
      main { width: min(100vw - 20px, 1480px); padding-top: 18px; }
      .filters { grid-template-columns: 1fr; }
      .summary { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <main>
    <header>
      <div>
        <h1>Codex usage dashboard</h1>
        <p class="subtitle">
          Tokens, tool calls, models, and conversation distribution from local
          OpenTelemetry logs.
        </p>
      </div>
      <div class="meta">
        <div id="generatedAt"></div>
        <div id="sourcePath"></div>
      </div>
    </header>

    <section class="filters" aria-label="Filters">
      <label>Search
        <input id="searchInput" placeholder="Folder, title, id, tool">
      </label>
      <details class="project-filter" id="projectFilter">
        <summary id="projectFilterSummary">All projects</summary>
        <div class="project-options" id="projectOptions"></div>
      </details>
      <label>Model
        <select id="modelFilter"></select>
      </label>
      <label>Tool
        <select id="toolFilter"></select>
      </label>
      <label>From
        <input id="startDate" type="date">
      </label>
      <label>To
        <input id="endDate" type="date">
      </label>
      <label>Min tokens
        <input id="minTokens" type="number" min="0" step="1000" placeholder="0">
      </label>
      <button id="resetFilters" type="button">Reset</button>
    </section>

    <section class="summary" id="summaryCards" aria-label="Summary"></section>
    <div class="warning" id="chartWarning" hidden>
      Chart.js is not available. Check the CDN connection or use the table below.
    </div>

    <section class="charts" aria-label="Charts">
      <article class="chart-card">
        <h2>Tokens by project</h2>
        <canvas id="projectTokensChart"></canvas>
      </article>
      <article class="chart-card">
        <h2>Conversation token distribution</h2>
        <canvas id="tokenHistogramChart"></canvas>
      </article>
      <article class="chart-card">
        <h2>Top conversations</h2>
        <canvas id="topConversationsChart"></canvas>
      </article>
      <article class="chart-card">
        <h2>Tool calls vs tokens</h2>
        <canvas id="scatterChart"></canvas>
      </article>
      <article class="chart-card">
        <h2>Top tools</h2>
        <canvas id="toolsChart"></canvas>
      </article>
    </section>

    <section class="table-wrap" aria-label="Conversation table">
      <div class="table-head">
        <h2>Conversations</h2>
        <div class="path" id="resultCount"></div>
      </div>
      <table>
        <thead>
          <tr>
            <th>Conversation</th>
            <th>Project path</th>
            <th class="num">Total</th>
            <th class="num">Input</th>
            <th class="num">Output</th>
            <th class="num">Reasoning</th>
            <th class="num">Tool tok</th>
            <th class="num">Cached</th>
            <th class="num">Calls</th>
            <th>Tools</th>
            <th>Model</th>
            <th>First / last</th>
            <th>ID</th>
          </tr>
        </thead>
        <tbody id="conversationRows"></tbody>
      </table>
      <div class="empty" id="emptyState" hidden>No conversations match the filters.</div>
    </section>
  </main>

  <script id="dashboard-data" type="application/json">__DASHBOARD_DATA__</script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <script>
    const DATA = JSON.parse(document.getElementById('dashboard-data').textContent);
    const COLORS = ['#0f766e', '#2563eb', '#dc2626', '#b7791f', '#7c3aed', '#0891b2'];
    const charts = {};
    const controls = {
      search: document.getElementById('searchInput'),
      project: document.getElementById('projectFilter'),
      projectOptions: document.getElementById('projectOptions'),
      projectSummary: document.getElementById('projectFilterSummary'),
      model: document.getElementById('modelFilter'),
      tool: document.getElementById('toolFilter'),
      start: document.getElementById('startDate'),
      end: document.getElementById('endDate'),
      minTokens: document.getElementById('minTokens'),
      reset: document.getElementById('resetFilters')
    };

    document.getElementById('generatedAt').textContent =
      `Generated ${DATA.generated_at || '-'}`;
    document.getElementById('sourcePath').textContent = DATA.otel_log || '';

    function fmt(value) {
      return Number(value || 0).toLocaleString();
    }

    function token(conversation, key) {
      return Number((conversation.tokens || {})[key] || 0);
    }

    function day(value) {
      return value ? String(value).slice(0, 10) : '';
    }

    function topToolNames(conversation) {
      return Object.keys(conversation.tools || {});
    }

    function unique(values) {
      return [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b));
    }

    function addOptions(select, values, label) {
      select.innerHTML = '';
      const all = new Option(label, '');
      select.add(all);
      for (const value of values) {
        select.add(new Option(value, value));
      }
    }

    function setupProjectOptions(values) {
      controls.projectOptions.innerHTML = '';
      for (const value of values) {
        const option = document.createElement('label');
        option.className = 'project-option';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.value = value;
        checkbox.addEventListener('change', () => {
          updateProjectSummary();
          update();
        });
        option.append(checkbox, document.createTextNode(value));
        controls.projectOptions.append(option);
      }
      updateProjectSummary();
    }

    function selectedProjects() {
      return Array.from(controls.projectOptions.querySelectorAll('input:checked'))
        .map((item) => item.value);
    }

    function updateProjectSummary() {
      const selected = selectedProjects();
      if (!selected.length) {
        controls.projectSummary.textContent = 'All projects';
        return;
      }
      if (selected.length === 1) {
        controls.projectSummary.textContent = selected[0];
        return;
      }
      controls.projectSummary.textContent = `${selected.length} projects selected`;
    }

    function setupFilters() {
      const conversations = DATA.conversations || [];
      setupProjectOptions(
        unique(conversations.map((item) => item.project_folder || item.project))
      );
      addOptions(controls.model, unique(conversations.map((item) => item.model)), 'All models');
      addOptions(controls.tool, unique(conversations.flatMap(topToolNames)), 'All tools');
      for (const control of Object.values(controls)) {
        if (
          control
          && control !== controls.reset
          && control !== controls.project
          && control !== controls.projectOptions
          && control !== controls.projectSummary
        ) {
          control.addEventListener('input', update);
          control.addEventListener('change', update);
        }
      }
      controls.reset.addEventListener('click', () => {
        for (const control of Object.values(controls)) {
          if (
            control
            && control !== controls.reset
            && control !== controls.project
            && control !== controls.projectOptions
            && control !== controls.projectSummary
          ) {
            control.value = '';
          }
        }
        for (const checkbox of controls.projectOptions.querySelectorAll('input')) {
          checkbox.checked = false;
        }
        updateProjectSummary();
        update();
      });
    }

    function filteredConversations() {
      const query = controls.search.value.trim().toLowerCase();
      const projects = selectedProjects();
      const model = controls.model.value;
      const tool = controls.tool.value;
      const start = controls.start.value;
      const end = controls.end.value;
      const minTokens = Number(controls.minTokens.value || 0);
      return (DATA.conversations || []).filter((conversation) => {
        const haystack = [
          conversation.label,
          conversation.project,
          conversation.project_folder,
          conversation.thread_name,
          conversation.conversation_id,
          conversation.short_conversation_id,
          ...topToolNames(conversation)
        ].join(' ').toLowerCase();
        if (query && !haystack.includes(query)) return false;
        const projectMismatch = projects.length > 0
          && !projects.includes(conversation.project_folder)
          && !projects.includes(conversation.project);
        if (projectMismatch) {
          return false;
        }
        if (model && conversation.model !== model) return false;
        if (tool && !(conversation.tools || {})[tool]) return false;
        if (minTokens && token(conversation, 'total') < minTokens) return false;
        const first = day(conversation.first_seen);
        const last = day(conversation.last_seen);
        if (start && last && last < start) return false;
        if (end && first && first > end) return false;
        return true;
      });
    }

    function aggregate(conversations) {
      const tokens = {};
      const tools = {};
      const projects = {};
      for (const conversation of conversations) {
        const project = conversation.project_folder || conversation.project || 'unknown';
        projects[project] ||= { total: 0, input: 0, output: 0, reasoning: 0, tool: 0 };
        for (const key of ['total', 'input', 'output', 'reasoning', 'tool', 'cached']) {
          tokens[key] = (tokens[key] || 0) + token(conversation, key);
          projects[project][key] = (projects[project][key] || 0) + token(conversation, key);
        }
        for (const [name, count] of Object.entries(conversation.tools || {})) {
          tools[name] = (tools[name] || 0) + Number(count || 0);
        }
      }
      return { tokens, tools, projects };
    }

    function updateSummary(conversations, totals) {
      const cards = [
        ['Total tokens', totals.tokens.total],
        ['Input', totals.tokens.input],
        ['Output', totals.tokens.output],
        ['Reasoning', totals.tokens.reasoning],
        ['Tool tokens', totals.tokens.tool],
        ['Cached', totals.tokens.cached],
        ['Tool calls', conversations.reduce((sum, item) => sum + Number(item.tool_calls || 0), 0)],
        ['Conversations', conversations.length]
      ];
      document.getElementById('summaryCards').innerHTML = cards.map(([label, value]) => `
        <div class="metric"><span>${label}</span><strong>${fmt(value)}</strong></div>
      `).join('');
    }

    function chart(id, config) {
      if (!window.Chart) {
        document.getElementById('chartWarning').hidden = false;
        return;
      }
      if (charts[id]) charts[id].destroy();
      charts[id] = new Chart(document.getElementById(id), config);
    }

    function updateCharts(conversations, totals) {
      const projectRows = Object.entries(totals.projects)
        .sort((a, b) => b[1].total - a[1].total)
        .slice(0, 12);
      chart('projectTokensChart', {
        type: 'bar',
        data: {
          labels: projectRows.map(([name]) => name),
          datasets: ['input', 'output', 'reasoning', 'tool'].map((key, index) => ({
            label: key,
            data: projectRows.map(([, value]) => value[key] || 0),
            backgroundColor: COLORS[index]
          }))
        },
        options: {
          responsive: true,
          scales: { x: { stacked: true }, y: { stacked: true } },
          plugins: { legend: { position: 'bottom' } }
        }
      });

      const buckets = histogram(conversations);
      chart('tokenHistogramChart', {
        type: 'bar',
        data: {
          labels: buckets.map((item) => item.label),
          datasets: [{ label: 'Conversations', data: buckets.map((item) => item.count),
            backgroundColor: '#0f766e' }]
        },
        options: { responsive: true, plugins: { legend: { display: false } } }
      });

      const top = conversations.slice(0, 15);
      chart('topConversationsChart', {
        type: 'bar',
        data: {
          labels: top.map((item) => truncate(item.label, 30)),
          datasets: [{ label: 'Total tokens', data: top.map((item) => token(item, 'total')),
            backgroundColor: '#2563eb' }]
        },
        options: {
          indexAxis: 'y',
          responsive: true,
          plugins: { legend: { display: false } }
        }
      });

      chart('scatterChart', {
        type: 'scatter',
        data: {
          datasets: [{
            label: 'Conversation',
            data: conversations.map((item) => ({
              x: Number(item.tool_calls || 0),
              y: token(item, 'total'),
              label: item.label
            })),
            backgroundColor: '#dc2626'
          }]
        },
        options: {
          responsive: true,
          plugins: {
            tooltip: {
              callbacks: {
                label: (ctx) => `${ctx.raw.label}: ${fmt(ctx.raw.y)} tokens, `
                  + `${fmt(ctx.raw.x)} calls`
              }
            }
          }
        }
      });

      const toolRows = Object.entries(totals.tools)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 10);
      chart('toolsChart', {
        type: 'doughnut',
        data: {
          labels: toolRows.map(([name]) => name),
          datasets: [{
            data: toolRows.map(([, count]) => count),
            backgroundColor: toolRows.map((_, index) => COLORS[index % COLORS.length])
          }]
        },
        options: { responsive: true, plugins: { legend: { position: 'bottom' } } }
      });
    }

    function histogram(conversations) {
      const defs = [
        ['0', 0, 0],
        ['1-10k', 1, 10000],
        ['10-50k', 10001, 50000],
        ['50-100k', 50001, 100000],
        ['100-500k', 100001, 500000],
        ['500k-1m', 500001, 1000000],
        ['1m+', 1000001, Number.MAX_SAFE_INTEGER]
      ];
      return defs.map(([label, min, max]) => ({
        label,
        count: conversations.filter((item) => {
          const value = token(item, 'total');
          return value >= min && value <= max;
        }).length
      }));
    }

    function updateTable(conversations) {
      const rows = document.getElementById('conversationRows');
      const empty = document.getElementById('emptyState');
      document.getElementById('resultCount').textContent =
        `${fmt(conversations.length)} visible conversations`;
      rows.innerHTML = '';
      empty.hidden = conversations.length > 0;
      const fragment = document.createDocumentFragment();
      for (const conversation of conversations) {
        const row = document.createElement('tr');
        row.innerHTML = `
          <td>
            <div class="label-main"></div>
            <div class="path"></div>
          </td>
          <td class="path"></td>
          <td class="num">${fmt(token(conversation, 'total'))}</td>
          <td class="num">${fmt(token(conversation, 'input'))}</td>
          <td class="num">${fmt(token(conversation, 'output'))}</td>
          <td class="num">${fmt(token(conversation, 'reasoning'))}</td>
          <td class="num">${fmt(token(conversation, 'tool'))}</td>
          <td class="num">${fmt(token(conversation, 'cached'))}</td>
          <td class="num">${fmt(conversation.tool_calls)}</td>
          <td></td>
          <td></td>
          <td class="path"></td>
          <td class="id" title=""></td>
        `;
        const cells = row.children;
        cells[0].querySelector('.label-main').textContent = conversation.label || '-';
        cells[0].querySelector('.path').textContent = conversation.thread_name || '';
        cells[1].textContent = conversation.project || '-';
        cells[9].append(...toolPills(conversation));
        cells[10].textContent = conversation.model || '-';
        cells[11].textContent = `${conversation.first_seen || '-'} / `
          + `${conversation.last_seen || '-'}`;
        cells[12].textContent = conversation.short_conversation_id || '-';
        cells[12].title = conversation.conversation_id || '';
        fragment.append(row);
      }
      rows.append(fragment);
    }

    function toolPills(conversation) {
      const tools = Object.entries(conversation.tools || {})
        .sort((a, b) => b[1] - a[1])
        .slice(0, 3);
      if (!tools.length) return [document.createTextNode('-')];
      return tools.map(([name, count]) => {
        const pill = document.createElement('span');
        pill.className = 'pill';
        pill.textContent = `${name} ${count}`;
        return pill;
      });
    }

    function truncate(value, limit) {
      value = String(value || '');
      return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
    }

    function update() {
      const conversations = filteredConversations();
      const totals = aggregate(conversations);
      updateSummary(conversations, totals);
      updateCharts(conversations, totals);
      updateTable(conversations);
    }

    setupFilters();
    update();
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
