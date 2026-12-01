"""Two-axis reports with case denominators, attempts, coverage and study limits."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from pathlib import Path

from ..evaluation.advanced import longitudinal_metrics, trace_metrics
from ..models import atomic_write, utcnow, write_json

REQUIREMENTS = [
    ("A01", "四业务族与40场景", "datasets/research40.py", "dataset_manifest"),
    ("A02", "实际交付及字节完整性", "collection/artifacts.py", "artifact_validation"),
    ("A03", "独立回测与因果变形", "evaluation/backtest.py", "independent_backtest"),
    ("B01", "数值、单位、期间和范围", "evaluation/rules.py", "numeric_fact_accuracy"),
    ("B02", "证据、真值、时间三轴", "evaluation/advanced.py", "evidence_claims"),
    ("B03", "来源可达与证据存档", "evaluation/sources.py", "source_manifest"),
    ("B04", "缺证与拒答", "evaluation/advanced.py", "required_abstention"),
    ("B05", "严重错误与置信度", "evaluation/advanced.py", "critical_error_task"),
    ("B06", "工具执行可观察性", "collection/events.py", "trace_metrics"),
    ("B07", "持续研究与版本更新", "evaluation/advanced.py", "longitudinal"),
    ("B08", "模式与提示配对", "datasets/research40.py", "paired_conditions"),
    ("B09", "外部指令干扰与冲突来源", "datasets/research40.py", "controlled_adversarial_cases"),
    ("B10", "跨产物数值一致性", "evaluation/pipeline.py", "cross_artifact"),
    ("B11", "错误库与可观察图", "evaluation/diagnostics.py", "failures"),
    ("B12", "聚类区间与缺失覆盖", "reporting/research.py", "cluster_statistics"),
    ("E01", "稳定提交意图与恢复", "runner/coordinator.py", "request_intents"),
    ("E02", "确认失败才重试，最多三次", "runner/coordinator.py", "attempt_records"),
    ("E03", "十路分批与失败隔离", "runner/coordinator.py", "batch_logs"),
    ("E04", "原生停止与远端核验", "integrations/qovest_client.py", "native_stop"),
    ("E05", "会话检查与凭证热更", "integrations/session.py", "session_logs"),
    ("E06", "后台退出与半小时自检", "launcher.py", "health"),
    ("R01", "开放论证人工复核", "evaluation/review.py", "review_queue"),
    ("R02", "本地账本与增量重算", "evaluation/ledger.py", "local_mechanism_study"),
    ("R03", "独立训练数据及SFT/DPO/RL入口", "training/", "training_readiness"),
    ("O01", "可追溯MD、CSV、JSON与网站", "reporting/builder.py", "report_assets"),
]


def cluster_interval(rows, seed=42):
    clusters = defaultdict(list)
    for r in rows:
        if r.get("value") is not None:
            clusters[r["cluster"]].append(r["value"])
    values = [sum(v) / len(v) for v in clusters.values()]
    if not values:
        return {"n_clusters": 0, "mean": None, "ci95": None}
    result = {
        "n_clusters": len(values),
        "mean": sum(values) / len(values),
        "ci95": None,
        "method": "equal_weight_cluster_percentile_bootstrap",
        "inference": "exploratory_no_significance_claim",
    }
    if len(values) >= 2:
        rng = random.Random(seed)
        samples = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(2000))
        result["ci95"] = [samples[49], samples[1949]]
    return result


def local_mechanism_study():
    from ..evaluation.ledger import Fact, FactLedger

    ledger = FactLedger()
    for name, value in (
        ("revenue", 1200),
        ("margin", 0.3),
        ("expense", 160),
        ("tax", 0.25),
        ("shares", 100),
    ):
        ledger.update(name, Fact(value, "canonical", "forecast", "self_authored_v1", 1))
    ledger.add_derived(
        "profit", ("revenue", "margin", "expense", "tax"), lambda r, m, e, t: (r * m - e) * (1 - t)
    )
    ledger.add_derived("eps", ("profit", "shares"), lambda p, s: p / s)
    before = dict(ledger.values)
    changed = ledger.update("margin", Fact(0.28, "canonical", "forecast", "self_authored_v2", 2))
    return {
        "source": "independent_local_deterministic_experiment",
        "before": before,
        "after": dict(ledger.values),
        "recomputed_nodes": changed,
        "full_recompute_equal": math.isclose(ledger.values["profit"], (1200 * 0.28 - 160) * 0.75),
        "scope": "known_dependency_graph_sanity_only_not_platform_improvement",
        "unchanged_inputs_preserved": all(
            before[k] == ledger.values[k] for k in ("revenue", "expense", "tax", "shares")
        ),
    }


def build_research_assets(directory: Path, manifest: dict, records: list[dict], csv_text) -> str:
    output = directory / "summaries"
    output.mkdir(exist_ok=True)
    groups = defaultdict(list)
    for r in records:
        groups[r.get("base_run_ref", r["run_ref"])].append(r)
    bases = []
    for base, attempts in groups.items():
        attempts.sort(key=lambda r: r.get("attempt", 1))
        first = attempts[0]
        last = attempts[-1]
        successful = next((a for a in attempts if a["status"] == "execution_completed"), None)
        selected = successful or last
        numeric = next(
            (
                s
                for s in selected.get("evaluation", {}).get("scores", [])
                if s["metric_id"] == "numeric_fact_accuracy"
            ),
            {},
        )
        bases.append(
            {
                "base_run_ref": base,
                "case_id": first["case_id"],
                "family": first["family"],
                "data_mode": first["case"]["data_mode"],
                "cluster": first["case"].get("cluster_id") or first["case_id"],
                "attempts": len(attempts),
                "first_execution_success": first["status"] == "execution_completed",
                "eventual_execution_success": bool(successful),
                "delivery_status": selected.get("artifact_status"),
                "numeric_accuracy": numeric.get("value"),
                "numeric_known": numeric.get("n_evaluated", 0),
                "numeric_expected": numeric.get("n_expected", 0),
                "first_numeric_errors": sum(
                    t.get("scores", {}).get("numeric_errors", 0)
                    for t in first.get("business_turns", [])
                ),
                "all_attempt_numeric_errors": sum(
                    t.get("scores", {}).get("numeric_errors", 0)
                    for a in attempts
                    for t in a.get("business_turns", [])
                ),
                "evaluation_status": selected.get("evaluation_status"),
                "code_reproduction": selected.get("verification", {})
                .get("backtest", {})
                .get("status"),
            }
        )
    atomic_write(output / "case_matrix.csv", csv_text(bases), private=True)
    metric_rows = []
    longitudinal = []
    traces = []
    paired = []
    for r in records:
        longitudinal.extend(longitudinal_metrics(r)["rows"])
        traces.append({"run_ref": r["run_ref"], **trace_metrics(r.get("business_turns", []))})
        for turn in r.get("business_turns", []):
            step = r["case"].get("steps", [])
            label = step[turn["step"]].get("condition_label") if step else None
            for score in turn.get("scores", {}).get("scores", []):
                metric_rows.append(
                    {
                        "run_ref": r["run_ref"],
                        "case_id": r["case_id"],
                        "family": r["family"],
                        "data_mode": r["case"]["data_mode"],
                        "step": turn["step"],
                        "condition": label or turn.get("condition"),
                        "requested_mode": turn.get("requested_mode", r["request_mode"]),
                        "metric_id": score["metric_id"],
                        "value": score.get("value"),
                        "status": score["status"],
                        "n_evaluated": score.get("n_evaluated", 0),
                        "n_expected": score.get("n_expected", 0),
                        "n_unknown": score.get("n_unknown", 0),
                        "method": score.get("method"),
                    }
                )
                if label and score["metric_id"] == "numeric_fact_accuracy":
                    paired.append(
                        {
                            "case_id": r["case_id"],
                            "condition": label,
                            "value": score.get("value"),
                            "observed_input_budget_comparable": False,
                        }
                    )
        for score in r.get("evaluation", {}).get("scores", []):
            metric_rows.append(
                {
                    "run_ref": r["run_ref"],
                    "case_id": r["case_id"],
                    "family": r["family"],
                    "data_mode": r["case"]["data_mode"],
                    "step": "final",
                    "condition": "final_delivery",
                    "requested_mode": r["request_mode"],
                    "metric_id": score["metric_id"],
                    "value": score.get("value"),
                    "status": score["status"],
                    "n_evaluated": score.get("n_evaluated", 0),
                    "n_expected": score.get("n_expected", 0),
                    "n_unknown": score.get("n_unknown", 0),
                    "method": score.get("method"),
                }
            )
    atomic_write(output / "metric_observations.csv", csv_text(metric_rows), private=True)
    atomic_write(output / "longitudinal.csv", csv_text(longitudinal), private=True)
    write_json(output / "tool_observations.json", traces)
    write_json(
        output / "paired_conditions.json",
        {
            "rows": paired,
            "scope": "within-case diagnostic probes; one scenario per contrast, no population causal claim; token budgets differ",
        },
    )
    coverage = []
    for metric in sorted({r["metric_id"] for r in metric_rows}):
        rows = [r for r in metric_rows if r["metric_id"] == metric]
        coverage.append(
            {
                "metric_id": metric,
                "observations": len(rows),
                "scored": sum(r["status"] == "scored" for r in rows),
                "needs_review": sum(r["status"] == "needs_review" for r in rows),
                "unavailable": sum(r["status"] == "unavailable" for r in rows),
                "not_applicable": sum(r["status"] == "not_applicable" for r in rows),
            }
        )
    atomic_write(output / "coverage.csv", csv_text(coverage), private=True)
    stats = {}
    for mode in ("controlled", "live"):
        rows = [
            {"cluster": b["cluster"], "value": b["numeric_accuracy"]}
            for b in bases
            if b["data_mode"] == mode
        ]
        stats[mode] = cluster_interval(rows, manifest["config"]["run"]["seed"])
    write_json(output / "cluster_statistics.json", stats)
    mechanism = local_mechanism_study()
    write_json(output / "local_mechanism_study.json", mechanism)
    write_json(
        output / "training_readiness.json",
        {
            "implemented": [
                "licensed_split_builder",
                "action_only_sft",
                "frozen_reference_dpo",
                "sampled_reinforce",
            ],
            "training_run_in_this_evaluation": False,
            "reason": "platform evaluation does not load trainable weights or training dependencies",
            "platform_improvement_claim": False,
            "required_resources": [
                "authorized local causal LM weights",
                "optional training dependencies",
                "appropriate training compute",
            ],
        },
    )
    requirements = [
        {
            "requirement_id": a,
            "description": b,
            "module": "src/qovest_eval/" + c,
            "evidence": d,
            "implementation_status": "implemented",
            "runtime_scope": "see_metric_coverage_and_capability_results",
        }
        for a, b, c, d in REQUIREMENTS
    ]
    atomic_write(output / "requirements_matrix.csv", csv_text(requirements), private=True)
    n = len(bases)
    success = sum(b["eventual_execution_success"] for b in bases)
    first = sum(b["first_execution_success"] for b in bases)
    numeric_known = sum(b["numeric_known"] for b in bases)
    numeric_expected = sum(b["numeric_expected"] for b in bases)
    origin = "离线合成替身" if manifest["trace_source"] == "fixture" else "Qovest实际运行"
    text = f"""# Qovest 投研平台：业务交付与算法可靠性评测

## 本次实验速览

本报告汇总批次 `{manifest["experiment_id"]}`，来源为{origin}。预注册基础案例{n}个，实际执行尝试{len(records)}次；首次执行成功{first}个，经允许重试后成功{success}个。重试仅针对确认的执行失败，不挑选内容质量最好的答案，也不覆盖首轮错误。最终选定交付中的预定义数值目标共{numeric_expected}项，可判定{numeric_known}项。报告同时提供业务交付、事实与证据、时间口径、独立回测、持续更新、可见工具和失败分类，并逐项展示不可评价范围。开放论证质量没有独立评审时保留待复核，不宣称完成全文幻觉审计。

更新时刻：{utcnow()}。报告中的评分以冻结目标和保存的逐轮证据为依据。

## 1. 样本、运行与预算

业务族各10个是本轮预注册目标，重复次数1；每个案例成功即结束，确认执行失败时最多尝试{manifest["config"]["run"]["max_attempts"]}次。独立任务每批至多{manifest["config"]["run"]["batch_size"]}个，并发不超过10。同一持续研究序列保持先后顺序。模式对照和记忆干预是预先设计的业务轮次，不是失败重试；其消息数量单独计入预算。请求模式只是产品模式，不代表独立底座。

|业务|基础案例|首次执行成功|最终执行成功|最终取得交付|有数值可判定目标|
|---|---|---|---|---|---|
"""
    for family in ("report", "backtest", "monitor", "futures"):
        subset = [b for b in bases if b["family"] == family]
        text += f"|{family}|{len(subset)}|{sum(b['first_execution_success'] for b in subset)}|{sum(b['eventual_execution_success'] for b in subset)}|{sum(b['delivery_status'] == 'retrieved' for b in subset)}|{sum(b['numeric_known'] > 0 for b in subset)}|\n"
    text += """
## 2. 专业用户的业务交付

研报验收覆盖必要问题、假设与事实区分、财务/估值复算及实际文件；回测验收区分策略建议、代码生成、运行声明、取得数据与隔离复跑；监控核验事件ID、重复、修订和时间边界；期货核验合约身份、乘数、汇率、时点和规则生效。收益为负不自动判策略工程失败。文件引用只是声明，取得字节、解析及独立复算分别记录。

完整交付类型及缺口记录在逐运行delivery_check中。默认空间文件与不同会话可能共享，程序要求独立输出目录并拒绝跨运行回读；无法由此证明服务端记忆完全隔离。

## 3. 准确性、幻觉与证据

数值正确率按已判定的预定义数值目标计算；同时报告已判定/要求目标的覆盖和正确目标/全部要求目标。缺少单位、期间、范围或无法解析时保留未知。绝对/相对容差在金标准中冻结，百分比、币种和金额尺度按类型处理。事实真伪、证据支持、时间合规是正交维度。

受控案例的证据支持率使用已登记来源、原文短句和独立金标准联合判断，仅适用于明确目标；它不是通用自然语言蕴含模型。开放任务中的URL、可达性和原文匹配只证明来源或引用位置，不证明论证正确。缺证断言与已证错误分开，未知不自动计为正确或错误。严重错误以预定义目标和任务影响标记；未审查全文时不声称“无严重幻觉”。

|技术指标|观察数|实际评分|待复核|不可用|不适用|
|---|---|---|---|---|---|
"""
    for row in coverage:
        text += (
            "|"
            + "|".join(
                str(row[k])
                for k in (
                    "metric_id",
                    "observations",
                    "scored",
                    "needs_review",
                    "unavailable",
                    "not_applicable",
                )
            )
            + "|\n"
        )
    text += """
## 4. 回测的独立验证

受控回测使用可信Decimal oracle核验区间收益、复利、换手和成本；因果策略按明确的信号成交契约重建仓位。生成的Python只允许在bubblewrap隔离环境执行，断网、清空环境、无私密认证/主目录挂载，限制CPU、内存、输出及系统调用。没有隔离能力就明确不可用，不回退宿主执行。

未来扰动、价格缩放和固定交易下提高成本分别检验前视、单位和成本实现。静态代码关键词只是线索，不作为已证实的泄漏。真实回测若没有交付可复跑代码与数据，独立验收记交付不足；不能用平台的收益声明替代复现。

## 5. 持续研究、版本与干预

六轮状态变化覆盖拆股、未确认订单、财报重述和假设下调，区分当前与历史版本。五个记忆条件分别为同会话、同空间新会话、全历史重放、最新材料和输入事实账本。计算受影响目标更新覆盖、旧值残留和不受影响目标漂移；缺少结构化可见字段时报告覆盖不足。

同空间可能存在平台级记忆，全历史和账本也改变输入预算，不能把结果直接解释为内部记忆架构的因果效果。配对实验是诊断探针，样本量不足时不制造统计显著性。最终正确不能抹去中间轮次错误。

## 6. 工具、Agent和故障归因

记录可见工具状态、延迟结果、子任务引用和根轮次用量；去重依据会话、消息和调用标识。只沿实际引用读取子任务，隐藏过程保持不可见。根轮次用量不再与子任务数字盲目相加。

失败库定位最早可观察错误，图的边区分真实引用、计算依赖和仅有顺序关系。没有交接证据时，不能把最终错误归因到某个内部Agent或训练方式。传播率仅在中间结果、最终断言和配对目标均可观察时计算；无可观察分母即N/A。

## 7. 重试、稳定性与统计

首次执行成功率与重试后的任务完成率分别报告。重试由失败触发，因而不是独立重复测量，不能据此计算同题随机稳定性或pass@k。每次失败和耗时均保留。超时任务需要先核验远端状态；未确认任务继续占活动名额，不会盲目重发或开启下一批。

质量统计按基础案例/发行人聚类，重复尝试不增加独立样本。冻结材料和开放实时任务分开汇总；区间是探索性bootstrap，样本或簇不足时不提供置信区间。跨指标不做未经预注册的加权总分。客户端观测耗时与平台实际计费口径不同，拿不到真实积分就保持未知。

## 8. 本地机制与可训练改进

已运行的本地账本实验验证已知DAG下毛利变化的增量重算、保持未变输入及与全量公式一致。这是受控工程sanity check，不是平台改进结果。训练数据使用自建且明确授权的train/dev/heldout划分，禁止把平台输出或私有推理默认为蒸馏语料。

SFT/DPO/工具交互训练使用独立的可执行入口和模型生成token掩码。未提供模型或算力时明确记录未运行，不能将训练接口当作已有能力提升；小服务器的本轮工作是平台评测和CPU独立核验，不冒充大模型训练实验。训练与平台黑盒结论分开报告。

## 9. 独立评审与结论范围

论证支持、重大遗漏、假设质量与风险解释进入有锚点的0—4分复核队列。人工或独立judge未实际填写时保留needs_review，不默认赋分。本报告完整呈现预注册测量、已运行证据、覆盖与限制；它不声称穷尽平台所有能力或自动判完开放研报全部语义。所有源码功能覆盖与运行证据逐项对应，不能以单元测试数量替代真实验收。

## 数据资产索引

|资产|路径|用途|
|---|---|---|
|基础案例矩阵|[case_matrix.csv](case_matrix.csv)|每案例一行，含首轮与最终结果|
|技术评分明细|[metric_observations.csv](metric_observations.csv)|每轮每指标、状态和分母|
|覆盖矩阵|[coverage.csv](coverage.csv)|评分/未知/不可用分开|
|持续研究|[longitudinal.csv](longitudinal.csv)|更新、残留、漂移|
|工具观察|[tool_observations.json](tool_observations.json)|可见状态和用量作用域|
|配对探针|[paired_conditions.json](paired_conditions.json)|模式与提示干预|
|聚类统计|[cluster_statistics.json](cluster_statistics.json)|独立簇与探索性区间|
|失败库|[failures.json](failures.json)|可观察错误与定位|
|需求对应|[requirements_matrix.csv](requirements_matrix.csv)|需求到模块及证据|
|本地机制|[local_mechanism_study.json](local_mechanism_study.json)|独立确定性实验|
|运行尝试|[results.json](results.json)|全部尝试，不隐藏失败|

原始答案、来源快照、文件、代码执行记录与登录关联仅在私有运行目录。公开分享应另行审核授权和隐私。报告和网站不包含真实凭证。
"""
    return text
