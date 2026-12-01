import json

import pytest

from qovest_eval.evaluation.rules import RuleEvaluator
from qovest_eval.models import CaseSpec


@pytest.mark.parametrize(
    "key,value,actual_unit,target_unit,expected",
    [
        ("eps", 1.5, "CNY_PER_SHARE", "CNY/share", 1),
        ("scenario_price", 30, "元/股", "CNY", 1),
        ("upside", 0.2, "SCALAR", "ratio", 1),
        ("upside", 0.2, "小数比率", "ratio", 1),
        ("upside", 0.2, "小数比率（相对参考价25元）", "ratio", 1),
        ("eps", 1.5, "CNY", "CNY/share", 0),
        ("profit", 150, "USD_million", "CNY_million", 0),
        ("profit", 150, "亿元", "百万元", 0),
        ("profit", 150, "元/股", "CNY", 0),
    ],
)
def test_unit_calibration_preserves_financial_dimensions(
    tmp_path, key, value, actual_unit, target_unit, expected
):
    case = CaseSpec(
        "calibration",
        "report",
        "unit check",
        gold={"numeric": {key: {"value": value, "unit": target_unit}}},
    )
    text = json.dumps(
        {"metrics": {key: value}, "claims": [{"metric": key, "value": value, "unit": actual_unit}]}
    )
    result = RuleEvaluator().evaluate(case, text, tmp_path)
    assert result["scores"][0]["value"] == expected
