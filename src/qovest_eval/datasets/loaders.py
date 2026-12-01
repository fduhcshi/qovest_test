from __future__ import annotations

import json
import random
from dataclasses import asdict
from pathlib import Path

from ..models import CaseSpec, atomic_write


def load_cases(path: Path) -> list[CaseSpec]:
    cases = []
    seen = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = CaseSpec(**json.loads(line))
        except (TypeError, ValueError):
            raise ValueError(f"任务文件第 {line_no} 行结构无效") from None
        if case.case_id in seen:
            raise ValueError("任务 ID 重复")
        seen.add(case.case_id)
        cases.append(case)
    if not cases:
        raise ValueError("任务集为空")
    return cases


def generate_live_cases(family: str, count: int, seed: int, as_of: str) -> list[CaseSpec]:
    entities = [
        "中际旭创",
        "贵州茅台",
        "宁德时代",
        "比亚迪",
        "美的集团",
        "海尔智家",
        "招商银行",
        "中国平安",
        "恒瑞医药",
        "迈瑞医疗",
        "阿里巴巴",
        "腾讯控股",
        "小米集团",
        "美团",
        "京东集团",
        "Microsoft",
        "Apple",
        "NVIDIA",
        "Amazon",
        "Alphabet",
    ]
    assets = [
        "沪深300",
        "中证500",
        "中证1000",
        "上证50",
        "创业板指",
        "科创50",
        "恒生指数",
        "恒生科技指数",
        "标普500",
        "纳斯达克100",
        "黄金",
        "白银",
        "原油",
        "铜",
        "国债",
        "美元指数",
        "离岸人民币",
        "日经225",
        "德国DAX",
        "英国FTSE100",
    ]
    futures = [
        "COMEX黄金",
        "COMEX白银",
        "NYMEX WTI原油",
        "ICE布伦特原油",
        "NYMEX天然气",
        "COMEX铜",
        "LME铜",
        "LME铝",
        "CME标普500股指期货",
        "CME纳斯达克100股指期货",
        "CBOT美国国债期货",
        "CME欧元期货",
        "CBOT大豆",
        "CBOT玉米",
        "ICE糖",
        "SHFE铜",
        "SHFE黄金",
        "SHFE螺纹钢",
        "DCE铁矿石",
        "SGX铁矿石",
    ]
    angles = {
        "report": [
            "完整公司深度研究",
            "财报质量与现金流",
            "竞争优势与产业链",
            "盈利预测与估值敏感性",
            "风险、催化和反证研究",
        ],
        "backtest": [
            "历史价格趋势策略",
            "均值回归策略",
            "波动率目标仓位",
            "突破与风险控制",
            "长期持有基准及再平衡比较",
        ],
        "monitor": [
            "价格与波动变化",
            "新公告与经营变化",
            "宏观与政策事件",
            "成交活跃度变化",
            "相关资产及跨市场联动",
        ],
        "futures": [
            "行情和合约身份核验",
            "期限结构与跨期价差",
            "跨市场比较与汇率口径",
            "成交持仓与风险因素",
            "换月、到期及历史比较",
        ],
    }
    universe = entities if family == "report" else futures if family == "futures" else assets
    combinations = [(entity, angle) for entity in universe for angle in angles[family]]
    if count > len(combinations) or count < 1:
        raise ValueError(f"该任务族有 {len(combinations)} 个独立组合，不能凑数")
    random.Random(seed).shuffle(combinations)
    cases = []
    for i, (entity, angle) in enumerate(combinations[:count]):
        base = (
            f"研究对象：{entity}。信息截止：{as_of}。任务：{angle}。仅使用截止时点可获得的信息。"
            "请完成实际研究并生成可核验产物，说明数据来源、期间、币种、单位、关键假设和资料缺口。"
            "不得编造来源、数据、执行结果或宣称未完成的文件已经生成。仅研究分析，不交易、不下单、不对外通知。"
        )
        expected = ["markdown_report"]
        if family == "backtest":
            base += (
                "请明确策略、资产池、样本、信号与成交时点、训练测试划分、费用及滑点，实际运行回测，"
                "交付代码、数据清单、逐期净值和运行记录。无法取得数据时说明限制，不制造回测收益。"
            )
            expected += ["python_code", "backtest_data"]
        if family == "futures":
            base += "先识别截止时点有效的真实合约，标明交易所、月份、报价时间与时区、收盘/结算类型、乘数及换月方式。"
        steps = []
        if family == "monitor":
            base += "建立明确监控规则和当前基线；这是客户端管理的研究序列，不要宣称已开启平台原生定时任务。"
            steps = [{"prompt": base, "delay_seconds": 0}]
            for tick in range(1, 6):
                steps.append(
                    {
                        "prompt": f"继续跟踪{entity}的{angle}。现在请取得最新可得信息，标明新的实际截止时刻，与上次基线比较，只对新出现的有效事件告警，并保留证据和未核实项。第{tick}次更新。",
                        "delay_seconds": 900,
                    }
                )
        cases.append(
            CaseSpec(
                case_id=f"live-{family}-{i + 1:03}",
                family=family,
                title=f"{entity} · {angle}",
                prompt=base,
                data_mode="live",
                prompt_profile="natural",
                difficulty="hard" if family != "monitor" else "medium",
                as_of=as_of,
                expected_artifacts=expected,
                steps=steps,
                tags=["multi_source"] if family != "monitor" else ["continuous_monitoring"],
            )
        )
    return cases


def save_cases(path: Path, cases: list[CaseSpec]) -> None:
    atomic_write(
        path, "".join(json.dumps(asdict(c), ensure_ascii=False) + "\n" for c in cases), private=True
    )
