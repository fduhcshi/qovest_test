"""Build the public project document from an explicitly synthetic run only."""

import argparse
import json
import platform
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

from qovest_eval.models import atomic_write, slug, write_json
from qovest_eval.reporting.builder import build_site, summarize
from qovest_eval.repository import Repository
from qovest_eval.settings import ROOT


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--experiment-id", required=True)
    p.add_argument("--test-results", default="work/pytest310-results.xml")
    p.add_argument("--report-path")
    args = p.parse_args()
    directory = ROOT / "outputs" / slug(args.experiment_id)
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["trace_source"] != "fixture":
        raise SystemExit("公开构建只接受合成夹具；真实材料需单独审核")
    records = Repository(directory).runs()
    rows = summarize(records)
    if not all(r["trace_source"] == "fixture" for r in rows):
        raise SystemExit("不能混入真实结果")
    suites = ET.parse(ROOT / args.test_results).getroot()
    tests = sum(int(s.attrib.get("tests", 0)) for s in suites.iter("testsuite"))
    failed = sum(
        int(s.attrib.get("failures", 0)) + int(s.attrib.get("errors", 0))
        for s in suites.iter("testsuite")
    )
    if failed:
        raise SystemExit("测试存在失败，不能生成通过报告")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    report = (
        ROOT / args.report_path
        if args.report_path
        else ROOT / "reports" / f"report_{now:%Y%m%d_%H%M%S}.md"
    )
    if report.exists() and not args.report_path:
        raise SystemExit("报告文件已存在")
    first_generated = now.isoformat()
    if report.exists():
        import re

        found = re.search(r"首次生成：(.+?)（Asia/Shanghai）", report.read_text())
        if found:
            first_generated = found.group(1)
    from qovest_eval.reporting.builder import csv_text
    from qovest_eval.reporting.research import build_research_assets

    template = build_research_assets(directory, manifest, records, csv_text)
    validation = {
        "python": platform.python_version(),
        "tests": tests,
        "failures": failed,
        "source": "pytest JUnit actual local run",
        "test_suite_timestamp": next(suites.iter("testsuite")).attrib.get("timestamp"),
        "fixture_experiment": directory.name,
        "created_at": now.isoformat(),
        "scope": "synthetic_toolchain_validation_only",
    }
    template += f"\n## 本地实现验收与本轮设计\n\n首次生成：{first_generated}（Asia/Shanghai）；更新：{now.isoformat()}。本次本地 Python {platform.python_version()} 实际运行了 {tests} 项测试，失败 {failed} 项；离线执行了 {len(rows)} 个运行，来自 {len({r['case_id'] for r in rows})} 个基础案例。这些结果只验证评测工具，不能用作平台排名。\n\n"
    suite_path = ROOT / "data/research40/cases.jsonl"
    if suite_path.exists():
        from qovest_eval.datasets.loaders import load_cases

        catalog = [
            dict(
                c.public(),
                requested_mode=__import__(
                    "qovest_eval.models", fromlist=["select_mode"]
                ).select_mode(c),
            )
            for c in load_cases(suite_path)
        ]
        atomic_write(directory / "summaries/case_catalog.csv", csv_text(catalog), private=True)
        template += "完整业务评测预注册40个基础案例，28个固定材料场景、12个开放场景；首轮76条业务消息，最多10路分批，成功不重复，确认失败最多3次。详细场景如下，表格是任务设计而非执行成绩。\n\n|编号|业务|场景|数据环境|轮次|\n|---|---|---|---|---|\n"
        for c in catalog:
            template += (
                f"|{c['case_id']}|{c['family']}|{c['title']}|{c['data_mode']}|{c['steps']}|\n"
            )
        template += "\n场景目录：[case_catalog.csv](case_catalog.csv)。\n"
    proof = ROOT / "work/server-sandbox-validation.json"
    if proof.exists():
        payload = json.loads(proof.read_text())
        if payload.get("status") == "passed":
            write_json(directory / "summaries/server-sandbox-validation.json", payload)
            template += "\nLinux服务器实际隔离验收已通过：标准策略独立复算、网络隔离、私密目录不可见、进程创建阻断及非有限数拒绝；此为本项目执行边界测试，不是Qovest策略得分。证据：[server-sandbox-validation.json](server-sandbox-validation.json)。\n"
    template += "\n训练入口参考：[DPO原论文](https://arxiv.org/abs/2305.18290)、[Transformers官方接口](https://huggingface.co/docs/transformers/main/model_doc/auto)。仅在提供有权使用的本地权重后运行；未开展金融模型训练或平台参数训练，不声称改善平台本身。\n"
    training_proof = ROOT / "work/training-smoke-validation.json"
    if training_proof.exists():
        proof_data = json.loads(training_proof.read_text())
        if proof_data.get("status") == "passed":
            write_json(directory / "summaries/training-smoke-validation.json", proof_data)
            template += f"\n独立训练工程验收：本地随机初始化{proof_data['parameters']}参数的微型GPT2，SFT/DPO/REINFORCE各执行2个优化步骤并保存权重。没有下载外部模型、没有使用平台输出，也没有据此评估金融研究能力或训练收益。证据：[training-smoke-validation.json](training-smoke-validation.json)。\n"
    for file in (directory / "summaries").iterdir():
        if file.suffix in {".csv", ".json"}:
            template = template.replace("](" + file.name + ")", "](../docs/" + file.name + ")")
    atomic_write(report, template)
    site_text = template.replace("../docs/", "./")
    build_site(
        ROOT / "docs",
        site_text,
        rows,
        {
            "trace_source": "fixture",
            "updated_at": now.isoformat(),
            "status": manifest["status"],
            "experiment_id": directory.name,
            "longitudinal": [
                row
                for record in records
                for row in record.get("verification", {}).get("longitudinal", {}).get("rows", [])
            ],
        },
        title="Qovest 投研评测研究",
        entrypoint="demo.html",
    )
    write_json(ROOT / "docs/validation.json", validation, private=False)
    for source in (directory / "summaries").iterdir():
        if source.suffix in {".csv", ".json"}:
            shutil.copyfile(source, ROOT / "docs" / source.name)
    if not (ROOT / "docs/site-validation.json").exists():
        write_json(
            ROOT / "docs/site-validation.json",
            {"status": "pending", "note": "尚未完成浏览器验收"},
            private=False,
        )
    print(
        json.dumps(
            {
                "report": str(report),
                "website": str(ROOT / "docs/demo.html"),
                "validation": validation,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
