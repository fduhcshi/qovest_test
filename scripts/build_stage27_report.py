"""Publish only aggregate study assets; account traces and raw outputs stay private."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from datetime import datetime
from zoneinfo import ZoneInfo

from qovest_eval.evaluation.ledger import Fact, FactLedger
from qovest_eval.evaluation.rules import RuleEvaluator
from qovest_eval.models import CaseSpec, atomic_write, write_json
from qovest_eval.reporting.builder import build_site
from qovest_eval.settings import ROOT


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
        "status": "阶段分析完成；原批次暂停",
        "longitudinal": load("longitudinal"),
        "numeric_scope_label": "全部保留业务轮次：数值匹配与覆盖",
        "summary_note": "选定27个完成案例，原计划40个；本页数值为事后校准并对称排除歧义的槽位匹配，不是全文正确率或幻觉率。",
        "supplements": {"run-00001": json.loads((data / "artifact_supplement.json").read_text())},
    }
    build_site(site, site_text, rows, metadata, title="Qovest · 27案例阶段性测评")
    extra = {
        "original": summary["original_counts"],
        "calibrated": summary["calibrated_counts"],
        "audited": summary["audited_counts"],
        "modes": modes,
    }
    atomic_write(
        site / "stage-data.js",
        "window.STAGE_EXTRA="
        + json.dumps(extra, ensure_ascii=False).replace("<", "\\u003c")
        + ";\n",
    )
    atomic_write(
        site / "stage-extra.js",
        """(function(){
      const d=window.STAGE_EXTRA;
      const c=echarts.init(document.getElementById('calibration-chart'));
      const groups=[d.original,d.calibrated,d.audited];
      c.setOption({animation:false,color:['#8681c7','#bc7185','#a4aec7','#83aadf'],tooltip:{trigger:'axis'},legend:{bottom:0},grid:{top:25,left:45,right:15,bottom:65},xAxis:{type:'category',data:['原规则','单位等价校准','歧义对称排除']},yAxis:{type:'value',name:'目标数'},series:[['correct','数值匹配'],['incorrect','不匹配'],['unknown','未知'],['excluded_protocol_ambiguity','题面歧义排除']].map(([key,name])=>({name,type:'bar',stack:'targets',data:groups.map(g=>g[key]||0)}))});
      const m=echarts.init(document.getElementById('mode-audit-chart'));
      m.setOption({animation:false,color:['#83aadf','#8681c7'],tooltip:{trigger:'axis'},legend:{bottom:0},grid:{top:25,left:45,right:15,bottom:65},xAxis:{type:'category',data:d.modes.map(r=>r.mode)},yAxis:{type:'value',name:'匹配目标 / 4',min:0,max:4,minInterval:1},series:[{name:'旧规则',type:'bar',data:d.modes.map(r=>r.original_correct)},{name:'单位校准后',type:'bar',data:d.modes.map(r=>r.calibrated_correct)}]});
      const appendix=document.getElementById('evidence-appendix');
      appendix.addEventListener('toggle',()=>{
        if(!appendix.open)return;
        requestAnimationFrame(()=>document.querySelectorAll(
          '#chart,#quality-chart,#memory-chart,#calibration-chart,#mode-audit-chart'
        ).forEach(el=>echarts.getInstanceByDom(el)?.resize()));
      });
      appendix.open=false;
      window.addEventListener('resize',()=>{if(appendix.open){c.resize();m.resize();}});
    })();""",
    )
    page = site / "index.html"
    html = page.read_text()
    block = '<section id="audit-figures"><div class="eyebrow">EVALUATOR AUDIT / 评测器校准</div><h2>评分变化需要有证据</h2><p>以下两图为固定分析范围，不随上方案例筛选变化。第一图始终覆盖同一174个原始目标；第二图仅为一个案例的三模式诊断，不作总体排名。</p><h3>原规则、单位校准与题面歧义排除</h3><div id="calibration-chart" class="analysis-chart"></div><h3>同一题的数值匹配：虚假的模式差异如何消失</h3><div id="mode-audit-chart" class="analysis-chart"></div></section>'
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
        '<nav><a href="#method">怎么评</a><a href="#meaning">结果怎么读</a>'
        '<a href="#data-index">证据与数据</a></nav>'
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
        + block
        + "</details>"
        + html[footer_start:]
    )
    html = html.replace(
        "</body>",
        '<script src="./stage-data.js"></script><script src="./stage-extra.js"></script></body>',
    )
    atomic_write(
        site / "assets/reading.css",
        """
.stage-reading {
  --ink: #262943;
  --muted: #525a74;
  --line: #dbdff0;
  --paper: #f9faff;
  --accent: #53499c;
  --chart-primary: #8681c7;
  --chart-secondary: #83aadf;
  background: linear-gradient(155deg, #f6f2ff 0, var(--paper) 420px);
}
.stage-reading aside {background: linear-gradient(155deg, #ebe3fa, #e6effc);}
.stage-reading main {max-width: 1240px; padding-top: 54px;}
.stage-reading article > h1, .stage-reading article > h2 {color: #363061;}
.stage-reading article strong {color: #3d3767;}
.stage-reading nav a {color: #464878;}
.stage-reading nav a:hover, .stage-reading nav a:focus-visible {color: var(--accent);}
.stage-reading article table th, .stage-reading #results th {
  color: #3b4269;
  background: #eaf0fc;
}
.stage-reading article table tr:nth-child(even) td {background: #f4f2fc;}
.stage-reading article code, .stage-reading article pre {background: #edeafa;}
.stage-reading button, .stage-reading select {border-color: #cbd0e8;}
.stage-reading button:hover {background: #ece8f9;}
.stage-reading article > h1 {margin: 0 0 24px; font-size: clamp(29px, 4vw, 44px);}
.stage-reading article > h2:first-of-type {border: 0; margin: 0; padding: 0;}
.stage-reading article {font-size: 16px;}
.stage-reading article p {max-width: 50em;}
.stage-reading aside .subnav, .stage-reading .side-bottom, .stage-reading .reload {display: none;}
.stage-reading details {margin: 34px 0 30px; border-block: 1px solid var(--line); padding: 14px 0;}
.stage-reading summary {cursor: pointer; color: var(--accent); font-weight: 650;}
.stage-reading details section:first-of-type {padding-top: 24px;}
@media(max-width:700px) {
  .stage-reading main {padding-top: 24px;}
  .stage-reading article {font-size: 15px;}
  .stage-reading td, .stage-reading th {min-width: 72px;}
}
""".strip()
        + "\n",
    )
    atomic_write(page, html)
    for p in data.iterdir():
        if p.suffix in {".csv", ".json"}:
            shutil.copyfile(p, site / p.name)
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
