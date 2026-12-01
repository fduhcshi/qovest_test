"""Visual reading aids for the frozen 27-case report."""

import re
from html import escape


def flow(title, cards, caption):
    steps = "".join(
        f"<li><strong>{escape(name)}</strong><p>{escape(description)}</p>"
        + (f"<code>{escape(module)}</code>" if module else "")
        + "</li>"
        for name, description, module in cards
    )
    return f"""<figure class="stage-figure">
  <h4>{title}</h4>
  <ol class="stage-flow">{steps}</ol>
  <figcaption>{caption}</figcaption>
</figure>"""


def chart(chart_id, title, caption):
    return f"""<figure class="stage-figure">
  <h4 id="{chart_id}-label">{title}</h4>
  <div class="stage-chart" id="{chart_id}" role="img"
    aria-labelledby="{chart_id}-label" aria-describedby="{chart_id}-note"></div>
  <figcaption id="{chart_id}-note">{caption}</figcaption>
</figure>"""


def insert(article, heading, anchor, figures, table_label=None):
    pattern = rf'<h3 id="[^"]*">{re.escape(heading)}</h3>'
    match = re.search(pattern, article)
    if not match:
        raise ValueError(f"Missing stage27 heading: {heading}")
    tail = article[match.end() :]
    if table_label:
        next_heading = re.search(r"<h[23] ", tail)
        section_end = next_heading.start() if next_heading else len(tail)
        section, following = tail[:section_end], tail[section_end:]
        section, count = re.subn(
            r"<table>.*?</table>",
            lambda m: (
                f'<details class="stage-table"><summary>{table_label}</summary>'
                f"{m.group(0)}</details>"
            ),
            section,
            count=1,
            flags=re.S,
        )
        if count != 1:
            raise ValueError(f"Missing stage27 table: {heading}")
        tail = section + following
    return article[: match.start()] + f'<h3 id="{anchor}">{heading}</h3>' + figures + tail


def illustrate(article, summary):
    evidence = f"""<div class="stage-glance">
  <a href="#sample-design"><strong>{summary["completed_cases"]} / {summary["original_planned_cases"]}</strong><span>完成案例／原计划</span></a>
  <a href="#scoring-audit"><strong>{summary["business_turns"]} 轮</strong><span>保留的业务对话</span></a>
  <a href="#signal-alignment"><strong>回测复算</strong><span>看仓位错一格的影响 →</span></a>
  <a href="#research-updates"><strong>持续研究</strong><span>看提供旧资料前后的差别 →</span></a>
</div>"""
    article = article.replace('<h2 id="method">', evidence + '<h2 id="method">', 1)
    framework = """<figure class="stage-figure">
  <h4>同一批任务，两条验收线</h4>
  <p class="diagram-root">研报 · 量化回测 · 市场监控 · 期货分析</p>
  <div class="diagram-branches">
    <div><strong>投研交付</strong><p>回答和文件拿到了吗？</p>
      <ul><li>核对必答项、下载文件和解析状态</li><li>查来源、复算策略、核对告警</li></ul></div>
    <div><strong>模型与 Agent 可靠性</strong><p>问题出在材料、推理还是工具步骤？</p>
      <ul><li>检查数值、单位、引用和可见工具记录</li><li>对照三种模式和五种持续更新条件</li></ul></div>
  </div>
  <figcaption>两条线共用原始证据；执行结束、交付完整和内容通过分别记录。</figcaption>
</figure>"""
    return_figures = chart(
        "positions-chart",
        "仓位逐期对照",
        "backtest-04。第 3、6 段是参考程序的持仓期；生成代码在第 4、7 段持仓。",
    ) + chart(
        "returns-chart",
        "同一组输入，收益结果不同",
        "backtest-04。使用同一组价格与成本，净收益相差约 5.04 个百分点。",
    )
    entries = [
        ("1. 评估结构", "evaluation-map", framework, "展开两条验收线的判断依据"),
        (
            "2. 样本和任务设计",
            "sample-design",
            chart(
                "sample-chart", "27 个完成案例分布", "按业务和题型拆分。样本只含执行完成的案例。"
            ),
            "展开样本计数表",
        ),
        (
            "3. 验收流程",
            "acceptance-flow",
            flow(
                "从任务要求到可复查的结论",
                [
                    ("核对交付", "确定必答项；记录文件取回、解析与哈希", None),
                    ("内容核验", "固定材料比参考答案；开放题抽查一手来源", None),
                    ("复算与对照", "逐期复算回测，检查告警、连续更新和模式差异", None),
                    ("复核评分", "保留原分，校准单位，统一处理有歧义的题面", None),
                ],
                "可从发现的差异回查到具体任务、轮次与验收依据。",
            ),
            None,
        ),
        (
            "5. 复核范围与复现方法",
            "code-flow",
            flow(
                "评测代码如何产出这份报告",
                [
                    ("定义用例", "四类业务、题面与参考结果", "datasets/research40.py"),
                    ("执行与留存", "记录任务状态、业务轮次和交付文件", "runner/coordinator.py"),
                    ("冻结后重评", "读取已完成案例，校准评分并复算", "evaluation/stage27.py"),
                    ("生成报告", "汇总派生表，渲染网页和交互图", "build_stage27_report.py"),
                ],
                "前三处模块在 src/qovest_eval 下，报告构建脚本在 scripts 下。",
            ),
            None,
        ),
        (
            "1. 资料清楚时，它能做对不少计算",
            "scoring-audit",
            chart(
                "calibration-chart",
                "同一批 174 个目标，两次修正评分口径",
                "12 项单位误报被纠正；歧义预测另列 20 项，剩余 154 项纳入主分析。",
            )
            + '<details class="stage-table"><summary>看一个题目的三模式复核</summary>'
            + chart(
                "mode-audit-chart",
                "单位校准后，三种模式在这一题均为 4 / 4",
                "report-03，每种模式各一次。此图的比较范围为同一道题。",
            )
            + "</details>",
            "展开三次评分计数表",
        ),
        (
            "2. 回测最值得关注的是交易信号用在哪一期",
            "signal-alignment",
            return_figures,
            "展开收益原始精度和总换手",
        ),
        (
            "3. 连续研究时，要把旧资料交代清楚",
            "research-updates",
            chart(
                "context-chart",
                "五种资料供给方式的匹配与未知项",
                "同一个基础案例，每种条件 6 轮、23 个保留目标。灰色表示无法判定。",
            ),
            "展开持续研究对照表",
        ),
        (
            "4. 真实业务能验收到哪一步",
            "file-delivery",
            chart(
                "delivery-chart",
                "27 个案例的文件交付状态",
                "按案例计数，包含 14 个无需文件的任务。",
            ),
            None,
        ),
    ]
    for heading, anchor, figures, table_label in entries:
        article = insert(article, heading, anchor, figures, table_label)
    return article
