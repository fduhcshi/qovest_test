"""Publish only aggregate study assets; account traces and raw outputs stay private."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from stage27_assets.figures import illustrate

from qovest_eval.evaluation.ledger import Fact, FactLedger
from qovest_eval.evaluation.rules import RuleEvaluator
from qovest_eval.models import CaseSpec, atomic_write, write_json
from qovest_eval.reporting.builder import build_site
from qovest_eval.settings import ROOT

ASSETS = Path(__file__).resolve().parent / "stage27_assets"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--analysis", default="outputs/stage27")
    parser.add_argument("--snapshot", default="data/frozen/outputs/research40-20261111-232355")
    a = parser.parse_args()
    analysis = ROOT / a.analysis
    data = analysis / "data"
    snapshot = ROOT / a.snapshot

    def load(n):
        return json.loads((data / (n + ".json")).read_text())

    summary = load("summary")
    # Older analysis directories included counts outside the published cohort.
    summary.pop("original_planned_cases", None)
    summary.pop("source_attempts", None)
    rows = load("case_matrix")
    modes = load("mode_comparison")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    report = ROOT / "reports/report_20261112_155013_stage27.md"
    text = report.read_text()
    # Supplemental delivery-channel assessment, kept out of the 61-turn denominator.
    r = json.loads((snapshot / "cases/run-00001/lifecycle.json").read_text())
    manifest = json.loads((snapshot / "cases/run-00001/artifacts/manifest.json").read_text())
    art = next(
        x
        for x in manifest["artifacts"]
        if x.get("local_file", "").endswith(".md") and x["status"] == "retrieved"
    )
    artifact_text = (snapshot / "cases/run-00001/artifacts" / art["local_file"]).read_text()
    supplement = RuleEvaluator().evaluate(
        CaseSpec(**r["case"]), artifact_text, analysis / "audit/report01_artifact"
    )
    n = supplement["scores"][0]
    write_json(
        data / "artifact_supplement.json",
        {
            "case_id": "report-01",
            "channel": "retrieved_markdown_not_business_chat",
            "n_evaluated": n["n_evaluated"],
            "n_expected": n["n_expected"],
            "correct": sum(x["truth_status"] == "correct" for x in n["details"]),
            "not_merged_into_business_turn_denominator": True,
        },
    )
    # Independent typed update experiment: actual deterministic execution, no platform claim.
    ledger = FactLedger()
    for name, value, unit in [
        ("revenue", 1200, "CNY_million"),
        ("margin", 0.3, "ratio"),
        ("expense", 160, "CNY_million"),
        ("tax", 0.25, "ratio"),
        ("shares", 200, "million_shares"),
    ]:
        ledger.update(name, Fact(value, unit, "forecast", "independent_synthetic_v1", 1))
    ledger.add_derived(
        "profit", ("revenue", "margin", "expense", "tax"), lambda r, m, e, t: (r * m - e) * (1 - t)
    )
    ledger.add_derived("eps", ("profit", "shares"), lambda p, s: p / s)
    before = dict(ledger.values)
    dirty = ledger.update("margin", Fact(0.28, "ratio", "forecast", "independent_synthetic_v2", 2))
    after = dict(ledger.values)
    mechanism = {
        "source": "independent_deterministic_sanity_check",
        "before": before,
        "after": after,
        "recomputed_nodes": dirty,
        "relative_reduction_interpretation_profit": (1200 * (0.28 * (1 - 0.28)) - 160) * 0.75,
        "full_recompute_equal": after["profit"] == 132,
        "platform_improvement_tested": False,
        "training_effect_tested": False,
    }
    write_json(data / "local_mechanism.json", mechanism)
    site = ROOT / "docs/stage27"
    site_text = text.replace("../docs/stage27/", "./")
    metadata = {
        "trace_source": "platform",
        "experiment_id": "stage27-frozen-analysis",
        "updated_at": now.isoformat(),
        "status": "案例分析完成",
        "longitudinal": load("longitudinal"),
        "numeric_scope_label": "全部保留业务轮次：数值匹配与覆盖",
        "summary_note": "分析覆盖27个完成案例。本页数值为事后校准并对称排除歧义的槽位匹配。",
        "supplements": {"run-00001": json.loads((data / "artifact_supplement.json").read_text())},
    }
    build_site(site, site_text, rows, metadata, title="Qovest · 27 个案例的投研测评")
    extra = {
        "original": summary["original_counts"],
        "calibrated": summary["calibrated_counts"],
        "audited": summary["audited_counts"],
        "modes": modes,
        "memory": load("memory_conditions"),
        "delivery": summary["artifact_case_statuses"],
        "backtest": next(row for row in load("backtest_audit") if row["case_id"] == "backtest-04"),
    }
    atomic_write(
        site / "stage-data.js",
        "window.STAGE_EXTRA="
        + json.dumps(extra, ensure_ascii=False).replace("<", "\\u003c")
        + ";\n",
    )
    shutil.copyfile(ASSETS / "stage-extra.js", site / "stage-extra.js")
    shutil.copyfile(ASSETS / "reading.css", site / "assets/reading.css")
    page = site / "index.html"
    html = page.read_text()
    overview_start = html.index('<section id="overview">')
    results_start = html.index('<section id="results">')
    report_start = html.index('<section id="method">')
    article_start = html.index("<article>", report_start)
    article_end = html.index("</article>", article_start) + len("</article>")
    footer_start = html.index("<footer>", article_end)
    article = html[article_start:article_end]
    for heading, anchor in [
        ("本次实验速览", "overview"),
        ("第一部分｜我们是怎么评的", "method"),
        ("第二部分｜这些结果到底说明什么", "meaning"),
        ("数据资产索引", "data-index"),
    ]:
        article = re.sub(
            r'<h2 id="[^"]*">' + heading + "</h2>",
            f'<h2 id="{anchor}">{heading}</h2>',
            article,
            count=1,
        )
    article = illustrate(article, summary)
    dashboard = (
        html[results_start:report_start]
        .replace(
            "数值正确率仅覆盖预定义且可解析的目标",
            "数值匹配率仅覆盖事后校准并保留的业务轮次目标",
        )
        .replace("按请求模式划分的样本数与完成数", "按基础案例初始请求模式划分的样本数与完成数")
        .replace("质量图使用最终交付的预定义目标", "质量图使用保留的业务轮次数值目标")
    )
    nav = (
        '<nav aria-label="报告目录"><a href="#method">怎么评</a>'
        '<a href="#code-flow">代码流程</a><a href="#meaning">结果怎么读</a>'
        '<a href="#signal-alignment">回测复算</a><a href="#research-updates">持续研究</a>'
        '<a href="#evidence-appendix">案例筛选</a><a href="#data-index">证据与数据</a></nav>'
    )
    head = re.sub(r"<nav>.*?</nav>", nav, html[:overview_start], count=1)
    head = head.replace("<body>", '<body class="stage-reading">')
    head = head.replace("</head>", '<link rel="stylesheet" href="./assets/reading.css"></head>')
    html = (
        head
        + '<span id="provenance" hidden></span><span id="updated" hidden></span>'
        + article
        + '<details id="evidence-appendix" open><summary>展开案例筛选、图表与导出</summary>'
        + dashboard
        + "</details>"
        + html[footer_start:]
    )
    html = html.replace(
        "</body>",
        '<script src="./stage-data.js"></script><script src="./stage-extra.js"></script></body>',
    )
    atomic_write(page, html)
    for p in data.iterdir():
        if p.suffix in {".csv", ".json"} and p.name != "summary.json":
            shutil.copyfile(p, site / p.name)
    write_json(site / "summary.json", summary, private=False)
    public_manifest = {
        "generated_at": now.isoformat(),
        "cohort": 27,
        "posthoc_calibration": True,
        "new_platform_requests": 0,
        "files": {
            str(p.relative_to(site)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in site.rglob("*")
            if p.is_file() and p.name != "public_manifest.json"
        },
    }
    write_json(site / "public_manifest.json", public_manifest, private=False)
    print(
        json.dumps(
            {"report": str(report), "site": str(site / "index.html"), "summary": summary},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
