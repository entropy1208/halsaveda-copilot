#!/usr/bin/env python3
"""
QLoRA fine-tune: Llama 3.2 3B Instruct on grounding-discipline training data.

MODEL CHANGE FROM LLAMA 3.1 8B (documented, not hidden):
The 8B model, even at 4-bit quantization, left almost no headroom on an
8GB/7.57GiB card. Getting it to run at all required stacking real quality
compromises: --lora-r 8 (half the intended rank), --batch-size 1,
MAX_SEQ_LENGTH shrunk toward 1024 (truncating exactly the longer
multi-entity training examples built to teach the hardest behavior), eval
and checkpointing disabled. Even after all of that, training still OOMed
partway through, reproducibly at the same point — consistent with specific
larger examples in the dataset exceeding the remaining budget, not just
generic fragmentation.

Rather than keep degrading training quality to force an oversized model onto
undersized hardware, switched to Llama 3.2 3B Instruct. At ~3B params, 4-bit
quantization uses roughly 2GB versus 8B's ~4.5-5GB, leaving enough headroom
to run FULL intended settings: r=16 (not 8), batch_size=2 (not 1),
MAX_SEQ_LENGTH=4096 (not 1024, so multi-entity examples aren't truncated),
eval and checkpointing re-enabled. A well-trained 3B adapter on full-quality
settings is a stronger result than a starved, truncated 8B adapter.

WHAT THIS TARGETS (not general knowledge — RAG already handles that):
Training data built around confirmed failure modes from the eval phase —
numeric fabrication under weak context, correctly saying "I don't know" and
stopping rather than guessing, keeping distinct entities/scenarios separate
rather than blending their specific numbers. See generate_training_data_v2.py
and EVAL_FINDINGS.md for the full evidence trail.

KNOWN DATA-LINEAGE GAP (unchanged from prior version, documented there too):
training_data_draft.jsonl stores only {"messages": [...]} — A/B/C/D category
labels aren't persisted. Category C is 100% reliably re-detectable via its
fixed template string; A/B/D are split randomly together.

HARDWARE TARGET: RTX 5060, 8GB VRAM (7.57GiB reported). If you still hit
OOM at these restored settings, reduce --batch-size before anything else,
then --lora-r — but exhaust those before considering MAX_SEQ_LENGTH, since
that's the one most likely to cost real training quality on this dataset.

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
OUTPUT_DIR = TRAIN_DIR / "halsaveda-lora-adapter-3b"

MODEL_NAME = "unsloth/Llama-3.2-3B-Instruct-bnb-4bit"
MAX_SEQ_LENGTH = 4096  # restored — full 3-source contexts fit without truncation

CATEGORY_C_TEMPLATE = (
    "The retrieved information doesn't specify this detail [Source 1] — "
    "please contact 1177 or your healthcare provider directly for this "
    "information."
)


# ---------------------------------------------------------------------- #
# Data pipeline — testable without a GPU (unchanged logic from 8B version,
# already verified against synthetic data and the real training file)
# ---------------------------------------------------------------------- #

def load_examples(path: Path) -> list[dict]:
    if not path.exists():
        print(f"ERROR: training data not found at {path}", file=sys.stderr)
        sys.exit(1)
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def is_category_c(example: dict) -> bool:
    answer = example["messages"][2]["content"]
    return answer.strip() == CATEGORY_C_TEMPLATE


def stratified_split(examples: list[dict], val_fraction: float,
                      rng: random.Random) -> tuple[list[dict], list[dict]]:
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


def to_llama32_text(example: dict, tokenizer) -> str:
    """
    Applies Llama 3.2's chat template. Same mechanism as 3.1 — both use the
    same underlying chat-template format via tokenizer.apply_chat_template.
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
# GPU-dependent training
# ---------------------------------------------------------------------- #

def run_training(args):
    from unsloth import FastLanguageModel
    from datasets import Dataset
    from trl import SFTTrainer, SFTConfig

    print(f"Loading {MODEL_NAME} in 4-bit...")
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=MODEL_NAME,
        max_seq_length=MAX_SEQ_LENGTH,
        load_in_4bit=True,
        dtype=None,
    )

    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
        lora_dropout=0.0,
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=args.seed,
    )

    examples = load_examples(DATA_PATH)
    rng = random.Random(args.seed)
    train_examples, val_examples = stratified_split(examples, args.val_split, rng)
    print_split_summary(train_examples, val_examples)

    train_texts = [to_llama32_text(e, tokenizer) for e in train_examples]
    val_texts = [to_llama32_text(e, tokenizer) for e in val_examples]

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
        eval_strategy="steps" if not args.no_eval else "no",
        eval_steps=25,
        save_strategy="epoch" if not args.no_save_checkpoints else "no",
        optim="adamw_8bit",
        weight_decay=0.01,
        lr_scheduler_type="cosine",
        seed=args.seed,
        max_seq_length=MAX_SEQ_LENGTH,
        dataset_text_field="text",
        packing=False,
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=train_dataset,
        eval_dataset=val_dataset if not args.no_eval else None,
        args=sft_config,
    )

    print(f"\nStarting training: {args.epochs} epochs, "
          f"batch_size={args.batch_size}, grad_accum={args.grad_accum} "
          f"(effective batch={args.batch_size * args.grad_accum}), "
          f"lora_r={args.lora_r}, max_seq_length={MAX_SEQ_LENGTH}")
    trainer.train()

    print(f"\nSaving adapter to {OUTPUT_DIR}")
    model.save_pretrained(str(OUTPUT_DIR))
    tokenizer.save_pretrained(str(OUTPUT_DIR))
    print("Done. Adapter saved — NOT merged into base weights.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--val-split", type=float, default=0.1)
    parser.add_argument("--lora-r", type=int, default=16,
                        help="Restored to full rank — 3B model should have headroom for this")
    parser.add_argument("--lora-alpha", type=int, default=16)
    parser.add_argument("--batch-size", type=int, default=2,
                        help="Restored to 2 — reduce to 1 only if this still OOMs")
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-eval", action="store_true",
                        help="Only use if OOM recurs — costs live validation tracking")
    parser.add_argument("--no-save-checkpoints", action="store_true",
                        help="Only use if OOM recurs — final adapter still saves regardless")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.dry_run:
        print("=== DRY RUN — data pipeline only, no model loaded ===")
        examples = load_examples(DATA_PATH)
        print(f"Loaded {len(examples)} total examples")
        rng = random.Random(args.seed)
        train, val = stratified_split(examples, args.val_split, rng)
        print_split_summary(train, val)
        return

    run_training(args)


if __name__ == "__main__":
    main()
