#!/usr/bin/env python3
"""
QLoRA fine-tune: Llama 3.1 8B Instruct on grounding-discipline training data.

WHAT THIS TARGETS (not general knowledge — RAG already handles that):
The training data (see generate_training_data_v2.py) was built specifically
around confirmed failure modes from the eval phase:
  - Numeric fabrication when context is weak/absent (hepatitis A/B pattern)
  - Correctly saying "I don't know" and stopping, not guessing (rubella
    retrieval-depth pattern)
  - Keeping distinct entities/scenarios separate rather than blending their
    specific numbers (birth-control pill-type conflation pattern)
This fine-tune teaches these as LEARNED BEHAVIOR, reducing reliance on a
long, multi-paragraph system prompt to enforce them every single call.

KNOWN DATA-LINEAGE GAP (documented, not hidden):
The training_data_draft.jsonl file stores only {"messages": [...]} — the
A/B/C/D category labels used during generation were NOT persisted to the
file. This means a fully category-stratified train/val split isn't possible
from the file alone. WORKAROUND: Category C examples are 100% reliably
detectable via their fixed template string (see CATEGORY_C_TEMPLATE below),
so those are stratified correctly. Categories A/B/D are split randomly
together — a real but bounded limitation, not silently ignored.

HARDWARE TARGET: RTX 5060, 8GB VRAM. 4-bit QLoRA keeps the base model at
~4-5GB, LoRA adapters add minimal overhead. If you hit OOM, reduce
per_device_train_batch_size first, then max_seq_length.

Usage:
    python train_lora.py --epochs 3 --val-split 0.1
"""

import argparse
import json
import random
import sys
from pathlib import Path

TRAIN_DIR = Path(__file__).parent
DATA_PATH = TRAIN_DIR / "training_data_draft.jsonl"
OUTPUT_DIR = TRAIN_DIR / "halsaveda-lora-adapter"

MODEL_NAME = "unsloth/Meta-Llama-3.1-8B-Instruct-bnb-4bit"
MAX_SEQ_LENGTH = 2048  # covers 3-source contexts (~2000 chars each) + answer

CATEGORY_C_TEMPLATE = (
    "The retrieved information doesn't specify this detail [Source 1] — "
    "please contact 1177 or your healthcare provider directly for this "
    "information."
)


# ---------------------------------------------------------------------- #
# Data pipeline — testable without a GPU
# ---------------------------------------------------------------------- #

def load_examples(path: Path) -> list[dict]:
    if not path.exists():
        print(f"ERROR: training data not found at {path}", file=sys.stderr)
        sys.exit(1)
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def is_category_c(example: dict) -> bool:
    """Category C examples are 100% identifiable — they always use the
    exact same fixed template as the assistant's answer."""
    answer = example["messages"][2]["content"]
    return answer.strip() == CATEGORY_C_TEMPLATE


def stratified_split(examples: list[dict], val_fraction: float,
                      rng: random.Random) -> tuple[list[dict], list[dict]]:
    """
    Splits into train/val. Category C is stratified precisely (detectable
    via exact template match). Everything else (A/B/D, indistinguishable
    from the file alone — see module docstring) is split randomly together.
    This is a documented partial-stratification, not full stratification.
    """
    cat_c = [e for e in examples if is_category_c(e)]
    other = [e for e in examples if not is_category_c(e)]

    rng.shuffle(cat_c)
    rng.shuffle(other)

    def split_list(lst):
        n_val = max(1, int(len(lst) * val_fraction)) if lst else 0
        return lst[n_val:], lst[:n_val]

    c_train, c_val = split_list(cat_c)
    o_train, o_val = split_list(other)

    train = c_train + o_train
    val = c_val + o_val
    rng.shuffle(train)
    rng.shuffle(val)
    return train, val


def to_llama31_text(example: dict, tokenizer) -> str:
    """
    Applies the Llama 3.1 chat template to a {"messages": [...]} example.
    Requires a real tokenizer (from the loaded model) — this function is
    GPU-pipeline-adjacent but the templating logic itself has no GPU
    dependency, just needs the tokenizer object.
    """
    return tokenizer.apply_chat_template(
        example["messages"], tokenize=False, add_generation_prompt=False
    )


def print_split_summary(train: list[dict], val: list[dict]) -> None:
    train_c = sum(1 for e in train if is_category_c(e))
    val_c = sum(1 for e in val if is_category_c(e))
    print(f"Train: {len(train)} examples ({train_c} category-C)")
    print(f"Val:   {len(val)} examples ({val_c} category-C)")


# ---------------------------------------------------------------------- #
# GPU-dependent training — everything below needs the real model loaded
# ---------------------------------------------------------------------- #

def run_training(args):
    # Imports deferred to here — this is the GPU-dependent boundary.
    # Everything above this function can be tested/imported without
    # torch/unsloth/CUDA being installed.
    from unsloth import FastLanguageModel
    from datasets import Dataset
    from trl import SFTTrainer, SFTConfig

    print(f"Loading {MODEL_NAME} in 4-bit...")
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=MODEL_NAME,
        max_seq_length=MAX_SEQ_LENGTH,
        load_in_4bit=True,
        dtype=None,  # auto-detect
    )

    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
        lora_dropout=0.0,  # 0 is optimized/faster in Unsloth, standard default
        bias="none",
        use_gradient_checkpointing="unsloth",  # memory-efficient, key for 8GB
        random_state=args.seed,
    )

    examples = load_examples(DATA_PATH)
    rng = random.Random(args.seed)
    train_examples, val_examples = stratified_split(examples, args.val_split, rng)
    print_split_summary(train_examples, val_examples)

    train_texts = [to_llama31_text(e, tokenizer) for e in train_examples]
    val_texts = [to_llama31_text(e, tokenizer) for e in val_examples]

    train_dataset = Dataset.from_dict({"text": train_texts})
    val_dataset = Dataset.from_dict({"text": val_texts})

    sft_config = SFTConfig(
        output_dir=str(OUTPUT_DIR),
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        warmup_ratio=0.05,
        logging_steps=10,
        eval_strategy="no",
        
        save_strategy="no",
        optim="adamw_8bit",  # memory-efficient optimizer, matters at 8GB
        weight_decay=0.01,
        lr_scheduler_type="cosine",
        seed=args.seed,
        max_seq_length=MAX_SEQ_LENGTH,
        dataset_text_field="text",
        packing=False,  # keep examples separate, don't concatenate/truncate
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=train_dataset,
        eval_dataset=val_dataset,
        args=sft_config,
    )

    print(f"\nStarting training: {args.epochs} epochs, "
          f"batch_size={args.batch_size}, grad_accum={args.grad_accum} "
          f"(effective batch={args.batch_size * args.grad_accum})")
    trainer.train()

    print(f"\nSaving adapter to {OUTPUT_DIR}")
    model.save_pretrained(str(OUTPUT_DIR))
    tokenizer.save_pretrained(str(OUTPUT_DIR))
    print("Done. Adapter saved — NOT merged into base weights, so the base")
    print("model download is still required at inference time alongside")
    print("this adapter (much smaller — typically tens of MB, not GB).")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--val-split", type=float, default=0.1)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=16)
    parser.add_argument("--batch-size", type=int, default=2,
                        help="Per-device batch size. Reduce to 1 if OOM on 8GB.")
    parser.add_argument("--grad-accum", type=int, default=4,
                        help="Gradient accumulation — effective batch = batch_size * grad_accum")
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dry-run", action="store_true",
                        help="Test data loading/splitting only, no GPU/model needed")
    args = parser.parse_args()

    if args.dry_run:
        print("=== DRY RUN — data pipeline only, no model loaded ===")
        examples = load_examples(DATA_PATH)
        print(f"Loaded {len(examples)} total examples")
        rng = random.Random(args.seed)
        train, val = stratified_split(examples, args.val_split, rng)
        print_split_summary(train, val)
        print("\nSample train example (raw messages, not yet templated):")
        print(json.dumps(train[0]["messages"][:2], ensure_ascii=False, indent=2)[:500])
        return

    run_training(args)


if __name__ == "__main__":
    main()
