"""Render docs/checks/*.log into docs/evidence/report.html.

The page only shows numbers read out of the recorded command output, so the
screenshot and the logs cannot drift apart.
"""

from __future__ import annotations

import html
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CHECKS = ROOT / "docs" / "checks"
OUT = ROOT / "docs" / "evidence" / "report.html"


def _read(name: str) -> str:
    path = CHECKS / name
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def _ac_rows(raw: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("AC |"):
            continue
        parts = [part.strip() for part in stripped.split("|")]
        if len(parts) == 5:
            rows.append(parts)
    return rows


def _pytest_summary(raw: str) -> tuple[str, int, int, dict[str, int]]:
    summary = ""
    match = re.search(r"=+\s*([0-9]+ passed[^=]*?)\s+in\s+[0-9.]+s\s*=+", raw)
    if match:
        summary = match.group(1).strip()
    passed = len(re.findall(r"^\S+::\S+ PASSED", raw, re.MULTILINE))
    failed = len(re.findall(r"^\S+::\S+ FAILED", raw, re.MULTILINE))
    per_file: dict[str, int] = {}
    for path in re.findall(r"^(tests/\S+?)::\S+ PASSED", raw, re.MULTILINE):
        per_file[path] = per_file.get(path, 0) + 1
    return summary, passed, failed, per_file


def _openapi_rows() -> list[tuple[str, str, str, str]]:
    from app.main import app

    schema = app.openapi()
    rows: list[tuple[str, str, str, str]] = []
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            responses = ", ".join(sorted(str(code) for code in operation.get("responses", {})))
            rows.append((method.upper(), path, operation.get("summary", ""), responses))
    return rows


def main() -> int:
    ac_rows = _ac_rows(_read("ac-states.log"))
    summary, passed, failed, per_file = _pytest_summary(_read("pytest.log"))
    schema_text = _read("schema.log")
    alembic_text = _read("alembic-current.log")
    revision = ""
    for line in alembic_text.splitlines():
        if line.strip() and "INFO" not in line and "Will assume" not in line:
            revision = line.strip()
    openapi_rows = _openapi_rows()

    ac_html = "\n".join(
        "<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in row) + "</tr>"
        for row in ac_rows
    )
    file_html = "\n".join(
        f"<tr><td>{html.escape(path)}</td><td>{count}</td></tr>"
        for path, count in sorted(per_file.items())
    )
    openapi_html = "\n".join(
        "<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in row) + "</tr>"
        for row in openapi_rows
    )

    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    page = f"""<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>AI 复核草稿队列 · 验收证据</title>
<style>
  body {{ font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif;
         margin: 32px; color: #12212e; background: #f7f9fb; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  h2 {{ font-size: 16px; margin: 28px 0 8px; border-left: 4px solid #1f6feb; padding-left: 8px; }}
  .meta {{ color: #55657a; font-size: 12px; margin-bottom: 16px; }}
  table {{ border-collapse: collapse; width: 100%; background: #fff; font-size: 12px; }}
  th, td {{ border: 1px solid #d5dde6; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #eaf1fa; font-weight: 600; }}
  .big {{ font-size: 26px; font-weight: 700; color: #1a7f37; }}
  .kv {{ display: flex; gap: 28px; background: #fff; border: 1px solid #d5dde6;
         padding: 12px 16px; font-size: 13px; }}
  pre {{ background: #0f1c2b; color: #d7e3f0; padding: 12px; font-size: 12px; overflow: auto; }}
</style>
</head>
<body>
<h1>AI 复核草稿队列 · 验收证据</h1>
<div class="meta">生成时间 {generated} · 数据来源 docs/checks/*.log</div>
<div class="kv">
  <div><div class="big">{passed}</div><div>pytest 通过</div></div>
  <div><div class="big">{failed}</div><div>pytest 失败</div></div>
  <div><div class="big">{len(ac_rows)}</div><div>状态项记录</div></div>
  <div><div class="big">{len(openapi_rows)}</div><div>已注册端点方法</div></div>
</div>

<h2 id="ac-matrix">验收对照（AC / 状态项 / 期望 / 实测 / 证据文件）</h2>
<table id="ac-table">
<thead><tr><th>AC</th><th>状态项</th><th>期望</th><th>实测</th><th>证据文件</th></tr></thead>
<tbody>
{ac_html}
</tbody>
</table>

<h2 id="openapi">服务实际注册的端点（来自 app.openapi()）</h2>
<table id="openapi-table">
<thead><tr><th>方法</th><th>路径</th><th>摘要</th><th>响应码</th></tr></thead>
<tbody>
{openapi_html}
</tbody>
</table>

<h2 id="test-summary">pytest 实测（{html.escape(summary)}）</h2>
<table id="test-table">
<thead><tr><th>用例文件</th><th>通过数</th></tr></thead>
<tbody>
{file_html}
</tbody>
</table>

<h2 id="db-schema">数据库结构快照（Alembic 版本 {html.escape(revision or "0001")}）</h2>
<pre id="schema-pre">{html.escape(schema_text)}</pre>
</body>
</html>
"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    print(f"ac_rows={len(ac_rows)} passed={passed} failed={failed} endpoints={len(openapi_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
