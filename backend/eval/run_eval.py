#!/usr/bin/env python3
"""
Run the full eval suite and write a combined summary.

Usage:
    python run_eval.py                  # all three evals
    python run_eval.py --skip-gen       # retrieval + crosslingual only (no LLM gen)
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

EVAL_DIR = Path(__file__).parent


def run(script: str) -> int:
    print(f"\n{'#'*60}\n# {script}\n{'#'*60}")
    return subprocess.call([sys.executable, str(EVAL_DIR / script)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-gen", action="store_true",
                        help="Skip faithfulness (the only expensive LLM-generation eval)")
    args = parser.parse_args()

    t0 = time.time()

    # Priority order: retrieval first (cheap, upstream), then generation, then cross-lingual
    run("retrieval_eval.py")
    if not args.skip_gen:
        run("faithfulness_eval.py")
    run("crosslingual_eval.py")

    print(f"\n{'='*60}")
    print(f"Full eval suite done in {round(time.time()-t0)}s")
    print(f"Results in: {EVAL_DIR / 'results'}/")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
