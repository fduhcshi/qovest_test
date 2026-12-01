"""Observed error locations, without claiming hidden agent causality."""


def diagnose(records: list[dict], directory=None) -> dict:
    failures = []
    graph = []
    propagation = []
    import json

    from .rules import structured_answer

    for record in records:
        turns = record.get("business_turns", [])
        previous = None
        for turn in turns:
            node = f"{record['run_ref']}:turn:{turn['step']}"
            if previous:
                graph.append(
                    {
                        "from": previous,
                        "to": node,
                        "relation": "observable_conversation_order",
                        "causal_attribution": "unproven",
                    }
                )
            previous = node
            score = next(
                (
                    s
                    for s in turn.get("scores", {}).get("scores", [])
                    if s["metric_id"] == "numeric_fact_accuracy"
                ),
                {},
            )
            for detail in score.get("details", []):
                if detail["truth_status"] == "incorrect":
                    failures.append(
                        {
                            "run_ref": record["run_ref"],
                            "case_id": record["case_id"],
                            "step": turn["step"],
                            "metric": detail["metric"],
                            "category": "numeric_or_scope_mismatch",
                            "severity": detail.get("severity", "major"),
                            "observed": detail.get("actual"),
                            "expected": detail.get("expected"),
                            "first_visible_location": f"cases/{record['run_ref']}/turns/business-{turn['step']:03}/claims.json",
                            "attribution": "visible_answer_only_internal_origin_unknown",
                        }
                    )
            if directory:
                path = (
                    directory
                    / "cases"
                    / record["run_ref"]
                    / "turns"
                    / f"business-{turn['step']:03}"
                    / "tool_calls.json"
                )
                calls = json.loads(path.read_text()) if path.exists() else []
                final = structured_answer(turn.get("text", "")).get("metrics", {})
                final = final if isinstance(final, dict) else {}
                target_map = {d["metric"]: d for d in score.get("details", [])}
                for call in calls:
                    tool_node = node + ":tool:" + str(call.get("toolCallId"))
                    graph.append(
                        {
                            "from": tool_node,
                            "to": node,
                            "relation": "tool_presentation_in_message",
                            "causal_attribution": "unproven_final_use",
                        }
                    )
                    content = call.get("content", {})
                    reference = content.get("reference", {}) if isinstance(content, dict) else {}
                    if reference.get("conversationId"):
                        graph.append(
                            {
                                "from": "conversation:" + str(reference["conversationId"]),
                                "to": tool_node,
                                "relation": "explicit_subtask_reference",
                                "causal_attribution": "reference_only",
                            }
                        )
                    visible = structured_answer(json.dumps(content, ensure_ascii=False)).get(
                        "metrics", {}
                    )
                    if not isinstance(visible, dict):
                        continue
                    for key, value in visible.items():
                        target = target_map.get(key, {})
                        if key in final and target.get("truth_status") == "incorrect":
                            propagation.append(
                                {
                                    "run_ref": record["run_ref"],
                                    "step": turn["step"],
                                    "metric": key,
                                    "tool_node": tool_node,
                                    "same_visible_value": value == final[key],
                                    "scope": "matching_structured_field_only_not_proven_causal_use",
                                }
                            )
        if record.get("error_code"):
            failures.append(
                {
                    "run_ref": record["run_ref"],
                    "case_id": record["case_id"],
                    "category": "execution_or_collection",
                    "error_code": record["error_code"],
                    "attribution": "local_observation",
                }
            )
    return {
        "failures": failures,
        "observable_graph": graph,
        "propagation": {
            "paired_error_fields": len(propagation),
            "same_error_value_rate": sum(p["same_visible_value"] for p in propagation)
            / len(propagation)
            if propagation
            else None,
            "observations": propagation,
            "unobservable_not_counted_as_success": True,
        },
        "scope": "predefined_targets_and_local_failures_not_exhaustive_hallucination_audit",
    }
