from __future__ import annotations

import csv
import html
import io
import json
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import markdown

from ..evaluation.diagnostics import diagnose
from ..models import atomic_write, write_json
from ..repository import Repository

ASSETS = Path(__file__).resolve().parents[1] / "web_assets"


def summarize(records: list[dict]) -> list[dict]:
    rows = []
    for r in records:
        turns = r.get("business_turns", [])
        scores = r.get("evaluation", {}).get("scores", [])
        numeric = next((s for s in scores if s["metric_id"] == "numeric_fact_accuracy"), {})
        details = numeric.get("details", [])
        temporal_errors = sum(t.get("scores", {}).get("numeric_errors", 0) for t in turns)
        rows.append(
            {
                "run_ref": r["run_ref"],
                "case_id": r["case_id"],
                "title": r["title"],
                "family": r["family"],
                "mode": r["request_mode"],
                "confirmed_mode": r.get("confirmed_mode"),
                "status": r["status"],
                "artifact_status": r.get("artifact_status", "pending"),
                "evaluation_status": r.get("evaluation_status", "pending"),
                "trace_source": r["trace_source"],
                "data_mode": r["case"]["data_mode"],
                "repeat": r["repeat"],
                "attempt": r.get("attempt", 1),
                "base_run_ref": r.get("base_run_ref", r["run_ref"]),
                "steps_completed": len(turns),
                "steps_expected": len(r["case"].get("steps") or [1]),
                "duration_seconds": sum(t.get("duration_seconds", 0) for t in turns),
                "tool_calls": sum(t.get("trace", {}).get("calls", 0) for t in turns),
                "numeric_accuracy": numeric.get("value"),
                "numeric_known": numeric.get("n_evaluated", 0),
                "numeric_expected": numeric.get("n_expected", 0),
                "numeric_unknown": numeric.get("n_unknown", 0),
                "numeric_correct": sum(d.get("truth_status") == "correct" for d in details),
                "all_turn_numeric_errors": temporal_errors,
                "review_pending": max(
                    0,
                    len(r.get("evaluation", {}).get("review_items", []))
                    - r.get("human_review", {}).get("final_completed", 0),
                ),
                "collection_messages": len(r.get("collection_turns", [])),
                "error_code": r.get("error_code"),
            }
        )
    return rows


def csv_text(rows: list[dict]) -> str:
    if not rows:
        return "run_ref,case_id,status\n"
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    for r in rows:
        writer.writerow(
            {
                k: ("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)
                for k, v in r.items()
            }
        )
    return out.getvalue()


def build_site(
    directory: Path,
    text: str,
    rows: list[dict],
    metadata: dict,
    *,
    title: str = "Qovest 研究评测",
    entrypoint: str = "index.html",
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    assets = directory / "assets"
    assets.mkdir(exist_ok=True)
    for name in ("style.css", "app.js", "echarts.min.js", "ECHARTS_LICENSE.txt"):
        shutil.copyfile(ASSETS / name, assets / name)
    atomic_write(directory / "report.md", text)
    atomic_write(directory / "results.csv", csv_text(rows))
    write_json(directory / "results.json", {"metadata": metadata, "rows": rows}, private=False)
    data = (
        json.dumps({"metadata": metadata, "rows": rows}, ensure_ascii=False, allow_nan=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    atomic_write(directory / "data.js", "window.PAGE_DATA = " + data + ";\n")
    # Escape raw HTML before Markdown conversion; model-provided tags can never execute.
    body = markdown.markdown(
        html.escape(text, quote=False),
        extensions=["tables", "fenced_code", "toc"],
        extension_configs={"toc": {"permalink": False}},
    )
    sections = "".join(
        '<a href="#' + html.escape(s["id"], quote=True) + '">' + html.escape(s["name"]) + "</a>"
        for s in [
            {"id": "overview", "name": "01 · 研究总览"},
            {"id": "results", "name": "02 · 可探索结果"},
            {"id": "diagnostic", "name": "03 · 质量与更新"},
            {"id": "method", "name": "04 · 完整研究文档"},
        ]
    )
    document = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light"><title>'
        + html.escape(title)
        + '</title><link rel="stylesheet" href="./assets/style.css"></head><body>'
    )
    document += (
        '<aside><a class="brand" href="#overview">Q<span> / </span>RESEARCH</a><p class="side-note">金融智能体 · 研究评测</p><nav>'
        + sections
        + '</nav><div class="side-bottom">业务交付 × 算法可靠性<br>可追溯 · 可复现 · 可复核</div></aside><main>'
    )
    document += (
        '<section id="overview"><div class="eyebrow">RESEARCH EVALUATION / 工作台</div><h1>'
        + html.escape(title)
        + '</h1><p class="lead">从实际投研交付，到事实、证据、工具与持续研究的可靠性。每项结果保留来源和评分边界。</p><div class="notice" id="provenance"></div><div class="overview-grid"><div><span>业务主线</span><strong>报告 · 回测 · 监控 · 期货</strong><p>同时检查回答、交付文件与独立验收。生成完成并不意味着内容准确。</p></div><div><span>算法主线</span><strong>事实 · 工具 · 记忆 · 故障</strong><p>用受控材料与多轮更新定位问题；不可观察的内部行为保留未知。</p></div></div><p class="meta" id="updated"></p></section>'
    )
    document += '<section id="results"><div class="eyebrow">RESULTS / 交互结果</div><h2>先看覆盖，再看分数</h2><p>筛选同时影响统计、图表、表格与 CSV 导出。数值正确率仅覆盖预定义且可解析的目标；未评分显示 N/A。耗时是本地观测值，模拟耗时不代表平台速度。</p><div class="filters"><label>业务族<select id="family"><option value="all">全部业务</option></select></label><label>请求模式<select id="mode"><option value="all">全部模式</option></select></label><label>执行状态<select id="state"><option value="all">全部状态</option></select></label><button id="reset">重置筛选</button><button id="csv">导出当前 CSV</button><button id="png">导出图表 PNG</button></div><div class="stats" id="stats" aria-live="polite"></div><div id="chart" role="img" aria-label="按请求模式划分的样本数与完成数"></div><div class="table-wrap"><table><thead><tr><th>样本 / 轮次</th><th>业务与模式</th><th>执行 / 文件</th><th>数值正确率与覆盖</th><th>全轮次错误</th><th>工具 / 耗时</th></tr></thead><tbody id="rows"></tbody></table></div><p id="empty" hidden>当前筛选没有样本。</p><p class="meta">工具数以可见轨迹去重统计；采集文件的补充轮次单列，不计入业务工具数。最终正确率不会覆盖此前轮次的错误。</p><label class="reload"><input type="checkbox" id="auto-refresh">每30秒重新加载本地结果页（运行器定期更新文件）</label><div class="download-links"><a href="./results.json" download>结果 JSON</a><a href="./report.md" download>完整 Markdown</a></div></section>'
    document += '<section id="diagnostic"><div class="eyebrow">DIAGNOSTICS / 评分与更新</div><h2>质量覆盖与持续研究</h2><p>以下两图随上方筛选变化。质量图使用最终交付的预定义目标；持续研究图使用逐轮状态义务。没有可判定数据的分组显示缺口，不填成满分。</p><div id="quality-chart" class="analysis-chart" role="img" aria-label="数值正确率和评分覆盖"></div><div id="memory-chart" class="analysis-chart" role="img" aria-label="持续研究更新覆盖"></div></section>'
    document += (
        '<section id="method"><div class="eyebrow">METHOD & EVIDENCE / 完整记录</div><p class="meta">以下正文和资产下载为全批次汇总，不随上方筛选改变。</p><article>'
        + body
        + '</article></section><footer>研究评测材料 · 所有未验证能力均保留明确边界。<br>ECharts 5.6.0 / Apache-2.0，许可证随页面分发。</footer></main><script src="./assets/echarts.min.js"></script><script src="./data.js"></script><script src="./assets/app.js"></script></body></html>'
    )
    atomic_write(directory / entrypoint, document)


class ReportBuilder:
    def __init__(self, directory: Path):
        self.directory = directory

    def build(self, *, site=True) -> Path:
        manifest_path = self.directory / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        records = Repository(self.directory).runs()
        rows = summarize(records)
        stamp = manifest.get("report_stamp") or datetime.now(ZoneInfo("Asia/Shanghai")).strftime(
            "%Y%m%d_%H%M%S"
        )
        if "report_stamp" not in manifest:
            manifest["report_stamp"] = stamp
            write_json(manifest_path, manifest)
        output = self.directory / "summaries"
        output.mkdir(exist_ok=True)
        write_json(
            output / "results.json",
            {
                "metadata": {
                    k: manifest.get(k)
                    for k in ("experiment_id", "trace_source", "created_at", "updated_at", "status")
                },
                "rows": rows,
            },
        )
        atomic_write(output / "results.csv", csv_text(rows), private=True)
        diagnostics = diagnose(records, self.directory)
        write_json(output / "failures.json", diagnostics)
        metrics = [
            {
                "run_ref": r["run_ref"],
                "case_id": r["case_id"],
                "family": r["family"],
                "request_mode": r["request_mode"],
                "metric_id": s["metric_id"],
                "status": s["status"],
                "value": s.get("value"),
                "n_evaluated": s.get("n_evaluated", 0),
                "n_expected": s.get("n_expected", 0),
                "n_unknown": s.get("n_unknown", 0),
                "method": s.get("method"),
            }
            for r in records
            for s in r.get("evaluation", {}).get("scores", [])
        ]
        atomic_write(output / "technical_metrics.csv", csv_text(metrics), private=True)
        business = []
        for family in sorted({r["family"] for r in rows}):
            subset = [r for r in rows if r["family"] == family]
            business.append(
                {
                    "family": family,
                    "planned": len(subset),
                    "execution_completed": sum(
                        r["status"] == "execution_completed" for r in subset
                    ),
                    "files_retrieved": sum(r["artifact_status"] == "retrieved" for r in subset),
                    "files_not_required": sum(
                        r["artifact_status"] == "not_required" for r in subset
                    ),
                    "numerically_evaluable": sum(r["numeric_known"] > 0 for r in subset),
                    "needs_review": sum(r["review_pending"] > 0 for r in subset),
                }
            )
        atomic_write(output / "business_matrix.csv", csv_text(business), private=True)
        from .research import build_research_assets

        text = build_research_assets(self.directory, manifest, records, csv_text)
        text += f"\n首次生成：{stamp}（Asia/Shanghai）。\n"
        path = output / f"report_{stamp}.md"
        atomic_write(path, text, private=True)
        if site:
            # Portable site uses local sibling copies; private audit links remain in source Markdown.
            site_text = (
                text.replace(
                    "[config](../config.public.yaml)", "`config.public.yaml`（本地实验目录）"
                )
                .replace("[manifest](../manifest.json)", "`manifest.json`（本地实验目录）")
                .replace("[cases](../cases/)", "`cases/`（本地实验目录）")
            )
            build_site(
                self.directory / "site",
                site_text,
                rows,
                {
                    "experiment_id": manifest["experiment_id"],
                    "trace_source": manifest["trace_source"],
                    "updated_at": manifest.get("updated_at"),
                    "status": manifest["status"],
                    "longitudinal": [
                        row
                        for record in records
                        for row in record.get("verification", {})
                        .get("longitudinal", {})
                        .get("rows", [])
                    ],
                    "mode_probes": [
                        {
                            "run_ref": record["run_ref"],
                            "step": turn["step"],
                            "mode": turn.get("requested_mode"),
                            "scores": turn.get("scores", {}).get("scores", [])[:2],
                        }
                        for record in records
                        if "mode_comparison" in record["case"].get("tags", [])
                        for turn in record.get("business_turns", [])
                    ],
                },
            )
            for asset in output.iterdir():
                if asset.suffix in {".csv", ".json"}:
                    shutil.copyfile(asset, self.directory / "site" / asset.name)
        return path
