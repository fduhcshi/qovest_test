"""Train a random tiny LM locally to verify interfaces, never a quality benchmark."""

import json
from datetime import datetime

import yaml

from qovest_eval.models import write_json
from qovest_eval.settings import ROOT
from qovest_eval.training.data import build_data
from qovest_eval.training.engine import train


def main():
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers, trainers
    from transformers import GPT2Config, GPT2LMHeadModel, PreTrainedTokenizerFast

    torch.set_num_threads(1)
    torch.manual_seed(42)
    tag = datetime.now().strftime("%Y%m%d-%H%M%S")
    work = ROOT / "work" / ("training-smoke-" + tag)
    build_data(work / "data")
    rows = [json.loads(line) for line in (work / "data/train.jsonl").read_text().splitlines()][:2]
    subset = work / "subset.jsonl"
    subset.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    tokenizer = Tokenizer(models.BPE(unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tokenizer.train_from_iterator(
        [r["prompt"] + r["chosen"] + r["rejected"] for r in rows],
        trainers.BpeTrainer(vocab_size=300, special_tokens=["[UNK]", "[EOS]", "[PAD]"]),
    )
    fast = PreTrainedTokenizerFast(
        tokenizer_object=tokenizer, unk_token="[UNK]", eos_token="[EOS]", pad_token="[PAD]"
    )
    weights = ROOT / ".private/models" / ("tiny-smoke-" + tag)
    model = GPT2LMHeadModel(
        GPT2Config(
            vocab_size=len(fast),
            n_positions=1024,
            n_ctx=1024,
            n_embd=16,
            n_layer=1,
            n_head=2,
            eos_token_id=fast.eos_token_id,
            pad_token_id=fast.pad_token_id,
        )
    )
    model.save_pretrained(weights, safe_serialization=True)
    fast.save_pretrained(weights)
    results = []
    for algorithm in ("sft", "dpo", "reinforce"):
        cfg = {
            "algorithm": algorithm,
            "model_path": str(weights),
            "dataset": str(subset),
            "output": str(work / algorithm),
            "epochs": 1,
            "learning_rate": 0.0001,
            "beta": 0.1,
            "seed": 42,
            "max_length": 1024,
            "device": "cpu",
            "max_new_tokens": 8,
        }
        config = work / (algorithm + ".yaml")
        config.write_text(yaml.safe_dump(cfg))
        results.append(train(config))
    result = {
        "status": "passed",
        "model": "random_initialized_tiny_GPT2",
        "parameters": sum(p.numel() for p in model.parameters()),
        "samples_per_algorithm": 2,
        "results": results,
        "scope": "actual optimizer/serialization smoke only; no quality improvement, no platform model training",
        "torch": torch.__version__,
    }
    write_json(ROOT / "work/training-smoke-validation.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
