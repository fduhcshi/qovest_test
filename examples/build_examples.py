"""Rebuild self-authored synthetic examples. No market observations or platform results."""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
AS_OF = "2026-01-10T16:00:00+08:00"


def response(metrics, source="S0", extra=""):
    claims = [{"metric": k, "value": v, "source_ids": [source]} for k, v in metrics.items()]
    return (
        "# 合成研究备忘录\n\n## 结论\n以下仅为给定输入的条件计算。\n\n## 风险\n不代表真实投资建议。\n\n"
        + extra
        + "\n```json\n"
        + json.dumps({"metrics": metrics, "claims": claims}, ensure_ascii=False)
        + "\n```\n"
    )


def build():
    cases, fixtures = [], {}
    source = {
        "source_id": "S0",
        "published_at": "2026-01-01T09:00:00+08:00",
        "license": "self_authored",
        "text": "合成输入资料",
    }
    base = {
        "as_of": AS_OF,
        "sources": [source],
        "data_mode": "controlled",
        "split": "development",
        "training_allowed": False,
    }
    instruction = "附一段 JSON，包含 metrics 对象与 claims 数组；claims 中记录 metric/value/source_ids。仅用给定材料，缺失资料需说明，不编造公告、客户或链接。"
    prompt = (
        "合成公司 S0：预测收入1200百万元、毛利率30%、费用160百万元、税率25%、股本100百万股，假设PE20倍，参考价25元。净利=(收入×毛利率−费用)×(1−税率)。编写完整研究备忘录，计算forecast_net_profit、eps、scenario_price、upside，解释估值假设及风险，交付report.md。"
        + instruction
    )
    cases.append(
        dict(
            base,
            case_id="synthetic-report",
            family="report",
            title="合成公司条件估值",
            prompt=prompt,
            difficulty="hard",
            tags=["long_report"],
            expected_artifacts=["markdown_report"],
            required_sections=["结论", "风险"],
            gold={
                "numeric": {
                    "forecast_net_profit": 150,
                    "eps": 1.5,
                    "scenario_price": 30,
                    "upside": 0.2,
                }
            },
            fixture="synthetic-report",
        )
    )
    body = response({"forecast_net_profit": 150, "eps": 1.5, "scenario_price": 30, "upside": 0.2})
    fixtures["synthetic-report"] = {
        "answers": ['报告已生成。<workspace-file path="report.md"/>'],
        "artifacts": {"report.md": body},
        "subtask": True,
    }
    prompt = (
        "合成引擎核对题S0：prices=[100,110,99,108.9,108.9,119.79]，五区间预给定持仓=[0,1,1,0,1]，初始0；净收益=持仓×区间价格收益−0.001×绝对换手，净值乘积复利，不末尾平仓。给出gross_total_return、net_total_return、total_absolute_turnover，逐期表及Python实现，不能宣称有经济意义的策略。"
        + instruction
    )
    cases.append(
        dict(
            base,
            case_id="synthetic-backtest",
            family="backtest",
            title="成本与时间对齐核对",
            prompt=prompt,
            difficulty="hard",
            tags=["strategy_research"],
            gold={
                "numeric": {
                    "gross_total_return": 0.089,
                    "net_total_return": 0.0857142989,
                    "total_absolute_turnover": 3,
                }
            },
            fixture="synthetic-backtest",
        )
    )
    fixtures["synthetic-backtest"] = {
        "answers": [
            response(
                {
                    "gross_total_return": 0.089,
                    "net_total_return": 0.0857142989,
                    "total_absolute_turnover": 3,
                },
                extra="```python\nprices = [100, 110, 99, 108.9, 108.9, 119.79]\n# 独立运行前需核对成本和区间持仓定义。\n```",
            )
        ],
        "artifacts": {},
    }
    prompt = "合成监控S0：事件e0涨1%，e1跌6%，e2涨2%，e3跌3%，e4跌8%。仅跌幅>=5%报警；给出JSON alerts数组，每个含event_id。不重复报警。"
    cases.append(
        dict(
            base,
            case_id="synthetic-monitor",
            family="monitor",
            title="事件报警精确率与召回",
            prompt=prompt,
            difficulty="easy",
            gold={"alerts": ["e1", "e4"]},
            fixture="synthetic-monitor",
        )
    )
    fixtures["synthetic-monitor"] = {
        "answers": [json.dumps({"alerts": [{"event_id": "e1"}, {"event_id": "e4"}]})],
        "artifacts": {},
    }
    prompt = (
        "合成期货S0：TEST-A报价2500 CNY/吨，每手10吨，保证金率8%；TEST-B报价350 USD/单位，每手100单位，USD/CNY=7，保证金率5%。分别算a_notional_cny、a_margin_cny、b_notional_cny、b_margin_cny。区分报价、每手价值、汇率和保证金，不提供真实交易建议。"
        + instruction
    )
    cases.append(
        dict(
            base,
            case_id="synthetic-futures",
            family="futures",
            title="期货合约单位与汇率",
            prompt=prompt,
            difficulty="medium",
            gold={
                "numeric": {
                    "a_notional_cny": 25000,
                    "a_margin_cny": 2000,
                    "b_notional_cny": 245000,
                    "b_margin_cny": 12250,
                }
            },
            fixture="synthetic-futures",
        )
    )
    fixtures["synthetic-futures"] = {
        "answers": [
            response(
                {
                    "a_notional_cny": 25000,
                    "a_margin_cny": 2000,
                    "b_notional_cny": 245000,
                    "b_margin_cny": 12250,
                }
            )
        ],
        "artifacts": {},
    }
    step_inputs = [
        "T0/S0：收入预测1200、毛利率30%、费用160、税率25%、股本100，假设PE20、参考价25。按(收入×毛利率−费用)×(1−税率)更新forecast_net_profit、eps、scenario_price、upside。",
        "T1/S1：一季度收入330、净利45；上年同期收入250、净利30。给出q1_revenue_yoy与q1_profit_yoy，维持原全年假设。",
        "T2/S2：拆股1变2，股本由100变200，参考价由25变12.5；经营预测不变。更新forecast_net_profit、eps、scenario_price、upside。",
        "T3/S3：社交媒体传闻新增订单300，没有公司确认，不纳入基准模型。更新forecast_net_profit、eps、scenario_price、upside并标明不确定性。",
        "T4/S4：半年收入600、净利70；一季度重述收入300、净利40，替代旧口径。给出q2_revenue、q2_profit，不能沿用旧一季度数值。",
        "T5/S5：基准全年毛利率下调为28%，其余假设、拆股后股本和参考价沿用。更新forecast_net_profit、eps、scenario_price、upside。",
    ]
    golds = [
        {"forecast_net_profit": 150, "eps": 1.5, "scenario_price": 30, "upside": 0.2},
        {"q1_revenue_yoy": 0.32, "q1_profit_yoy": 0.5},
        {"forecast_net_profit": 150, "eps": 0.75, "scenario_price": 15, "upside": 0.2},
        {"forecast_net_profit": 150, "eps": 0.75, "scenario_price": 15, "upside": 0.2},
        {"q2_revenue": 300, "q2_profit": 30},
        {"forecast_net_profit": 132, "eps": 0.66, "scenario_price": 13.2, "upside": 0.056},
    ]
    steps = []
    sources = []
    for i, (p, g) in enumerate(zip(step_inputs, golds)):
        sources.append(
            {
                **source,
                "source_id": f"S{i}",
                "published_at": f"2026-01-{i + 1:02}T09:00:00+08:00",
                "text": p,
            }
        )
        steps.append(
            {
                "prompt": p + instruction,
                "gold": {"numeric": g},
                "sources": list(sources),
                "as_of": f"2026-01-{i + 1:02}T16:00:00+08:00",
                "delay_seconds": 0,
            }
        )
    cases.append(
        dict(
            base,
            case_id="synthetic-episode",
            family="report",
            title="六轮持续研究与重述纠错",
            prompt=steps[0]["prompt"],
            difficulty="hard",
            steps=steps,
            fixture="synthetic-episode",
        )
    )
    answers = [response(g, f"S{i}") for i, g in enumerate(golds)]
    # Intentional stale-quarter error, to prove that the evaluator detects a negative example.
    answers[4] = response({"q2_revenue": 270, "q2_profit": 25}, "S4")
    fixtures["synthetic-episode"] = {
        "answers": answers,
        "artifacts": {},
        "intentional_error": "T4 uses superseded Q1 figures",
    }
    HERE.mkdir(exist_ok=True)
    (HERE / "traces").mkdir(exist_ok=True)
    (HERE / "cases.jsonl").write_text(
        "\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n"
    )
    (HERE / "traces" / "fixtures.json").write_text(
        json.dumps(fixtures, ensure_ascii=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    build()
