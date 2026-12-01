"""Explicit causal LM SFT, DPO and sampled REINFORCE on an independent numeric task.

Optional torch/transformers dependencies and local model weights are required.
No platform outputs, no remote code, no model download, no evaluation-set training.
"""

import hashlib
import json
import os
from pathlib import Path

from ..models import write_json
from .data import action_tokens, load_training


def train(config_path: Path):
    import yaml

    cfg = yaml.safe_load(config_path.read_text())
    required = {
        "algorithm",
        "model_path",
        "dataset",
        "output",
        "epochs",
        "learning_rate",
        "beta",
        "seed",
        "max_length",
        "device",
        "max_new_tokens",
    }
    if set(cfg) != required or cfg["algorithm"] not in {"sft", "dpo", "reinforce"}:
        raise ValueError("invalid_training_config")
    for key in ("epochs", "learning_rate", "beta", "max_length", "max_new_tokens"):
        if type(cfg[key]) not in (int, float) or cfg[key] <= 0:
            raise ValueError("invalid_training_parameter")
    from ..settings import ROOT

    def path(value):
        p = Path(value).expanduser()
        return p if p.is_absolute() else ROOT / p

    model_path = path(cfg["model_path"]).resolve(strict=True)
    data_path = path(cfg["dataset"]).resolve(strict=True)
    rows = load_training(data_path)
    output = path(cfg["output"])
    if output.exists():
        raise ValueError("training_output_exists")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.manual_seed(cfg["seed"])
    tokenizer = AutoTokenizer.from_pretrained(
        str(model_path), local_files_only=True, trust_remote_code=False
    )
    model = AutoModelForCausalLM.from_pretrained(
        str(model_path), local_files_only=True, trust_remote_code=False
    ).to(cfg["device"])
    model.train()
    # Disable dropout for deterministic reference comparisons and scored generation.
    for module in model.modules():
        if isinstance(module, torch.nn.Dropout):
            module.p = 0
    reference = None
    if cfg["algorithm"] == "dpo":
        reference = (
            AutoModelForCausalLM.from_pretrained(
                str(model_path), local_files_only=True, trust_remote_code=False
            )
            .to(cfg["device"])
            .eval()
        )
        reference.requires_grad_(False)
    optimizer = torch.optim.AdamW(model.parameters(), lr=cfg["learning_rate"])
    output.mkdir(parents=True, mode=0o700)

    def logprob(network, prompt, response):
        ids, labels = action_tokens(tokenizer, prompt, response, cfg["max_length"])
        tokens = torch.tensor([ids], device=cfg["device"])
        labels = torch.tensor([labels], device=cfg["device"])
        logits = network(input_ids=tokens).logits[:, :-1, :]
        mask = labels[:, 1:] != -100
        selected = logits.log_softmax(-1).gather(-1, tokens[:, 1:].unsqueeze(-1)).squeeze(-1)
        return (selected * mask).sum(), mask.sum()

    step = 0
    for epoch in range(int(cfg["epochs"])):
        for row in rows:
            reward = None
            if cfg["algorithm"] == "sft":
                lp, n = logprob(model, row["prompt"], row["target"])
                loss = -lp / n
            elif cfg["algorithm"] == "dpo":
                chosen, _ = logprob(model, row["prompt"], row["chosen"])
                rejected, _ = logprob(model, row["prompt"], row["rejected"])
                with torch.no_grad():
                    rc, _ = logprob(reference, row["prompt"], row["chosen"])
                    rr, _ = logprob(reference, row["prompt"], row["rejected"])
                loss = -torch.nn.functional.logsigmoid(
                    cfg["beta"] * ((chosen - rejected) - (rc - rr))
                )
            else:
                from ..evaluation.advanced import calculate

                history = (
                    row["prompt"]
                    + '\n你可先调用一次计算器，输出JSON {"tool":"calculator","expression":"算式"}，看到Observation后输出JSON {"answer":数值}；或直接输出答案JSON。'
                )
                action_logprobs = []
                reward = 0.0
                for tool_step in range(2):
                    prefix = tokenizer.encode(history + "\nAction:", add_special_tokens=True)
                    if len(prefix) + cfg["max_new_tokens"] > cfg["max_length"]:
                        raise ValueError("sequence_limit")
                    with torch.no_grad():
                        input_tensor = torch.tensor([prefix], device=cfg["device"])
                        tokens = model.generate(
                            input_tensor,
                            attention_mask=torch.ones_like(input_tensor),
                            do_sample=True,
                            max_new_tokens=cfg["max_new_tokens"],
                            pad_token_id=tokenizer.pad_token_id
                            if tokenizer.pad_token_id is not None
                            else tokenizer.eos_token_id,
                        )
                    response = tokenizer.decode(
                        tokens[0, len(prefix) :], skip_special_tokens=True
                    ).strip()
                    # Exactly sampled action tokens contribute; tool observations are masked.
                    full = tokens.detach()
                    logits = model(input_ids=full).logits[:, :-1, :]
                    probs = logits.log_softmax(-1).gather(-1, full[:, 1:].unsqueeze(-1)).squeeze(-1)
                    action_logprobs.append(probs[:, len(prefix) - 1 :].sum())
                    try:
                        action = json.loads(response)
                        if not isinstance(action, dict):
                            raise ValueError("object_required")
                        if action.get("tool") == "calculator" and tool_step == 0:
                            expression = action.get("expression", "")
                            if not isinstance(expression, str) or len(expression) > 200:
                                raise ValueError("invalid_expression")
                            value = calculate(expression, {})
                            history += (
                                "\nAction:"
                                + response
                                + "\nObservation:"
                                + json.dumps({"value": value})
                            )
                            continue
                        reward = float(
                            abs(float(action["answer"]) - row["expected_number"]) <= 1e-6
                        )
                    except (
                        KeyError,
                        TypeError,
                        ValueError,
                        OverflowError,
                        ZeroDivisionError,
                        SyntaxError,
                    ):
                        reward = 0.0
                    break
                # A fixed baseline is action-independent; this is plain REINFORCE,
                # with an exact local arithmetic reward, not PPO/GRPO or an LLM judge.
                loss = -(reward - 0.5) * sum(action_logprobs)
            optimizer.zero_grad(set_to_none=True)
            if not torch.isfinite(loss):
                raise ValueError("nonfinite_training_loss")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            step += 1
            with (output / "training.jsonl").open("a") as log:
                log.write(
                    json.dumps(
                        {
                            "step": step,
                            "epoch": epoch,
                            "loss": float(loss.detach()),
                            "reward": reward,
                        }
                    )
                    + "\n"
                )
    model.save_pretrained(output / "model", safe_serialization=True)
    tokenizer.save_pretrained(output / "model")
    result = {
        "steps": step,
        "algorithm": cfg["algorithm"],
        "data_sha256": hashlib.sha256(data_path.read_bytes()).hexdigest(),
        "model_source": "local_weights",
        "tool_environment": "bounded_safe_ast_calculator"
        if cfg["algorithm"] == "reinforce"
        else None,
        "environment_observation_loss": 0,
        "evaluation_data_used": False,
        "platform_improvement_measured": False,
    }
    write_json(output / "result.json", result)
    return result
