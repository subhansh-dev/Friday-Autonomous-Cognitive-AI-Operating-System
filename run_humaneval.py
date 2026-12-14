#!/usr/bin/env python3
"""
run_humaneval.py — FRIDAY HumanEval Benchmark
Runs FRIDAY's cognitive coding pipeline on OpenAI's HumanEval (164 problems).
Uses official evaluate_functional_correctness for scoring.

Usage:
    python run_humaneval.py [--max_tasks N] [--concurrency N]
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))

from human_eval.data import read_problems
from human_eval.evaluation import evaluate_functional_correctness


RESULTS_DIR = Path(__file__).parent / "brain" / "benchmark_results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
PREDICTIONS_FILE = RESULTS_DIR / "humaneval_predictions.jsonl"


def extract_function_body(code: str, prompt: str) -> str:
    """Extract the function body from FRIDAY's generated code.

    For HumanEval, prompt + completion must form a valid Python program.
    The completion should be the indented function body (4-space indent).
    """
    import re

    # Try to extract from markdown code blocks first
    code_blocks = re.findall(r'```(?:python)?\s*\n(.*?)```', code, re.DOTALL)
    if code_blocks:
        code = max(code_blocks, key=len)

    # Find the function definition
    match = re.search(r'(def\s+\w+\([^)]*\)(?:\s*->\s*[^:]+)?:\s*\n)(.*)', code, re.DOTALL)
    if match:
        body = match.group(2).rstrip()
        # The body should already be indented from the def line
        # Just return it as-is
        return body

    # Fallback: return everything after stripping imports
    lines = code.strip().split('\n')
    body_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('import ') or stripped.startswith('from '):
            continue
        if stripped.startswith('# requires:') or stripped.startswith('#!/'):
            continue
        body_lines.append(line)
    return '\n'.join(body_lines).strip()


def run_humaneval(max_tasks: int = 20, concurrency: int = 1):
    """Run FRIDAY on HumanEval problems."""
    problems = read_problems()
    task_ids = sorted(problems.keys())[:max_tasks]

    print("=" * 60)
    print(f"FRIDAY HumanEval Benchmark — {len(task_ids)} problems")
    print("=" * 60)

    # Clear old predictions
    if PREDICTIONS_FILE.exists():
        PREDICTIONS_FILE.unlink()

    passed = 0
    failed = 0
    errors = 0
    total_time = 0

    for i, task_id in enumerate(task_ids):
        problem = problems[task_id]
        prompt = problem["prompt"]
        entry_point = problem["entry_point"]

        print(f"\n[{i+1}/{len(task_ids)}] {task_id} — {entry_point}")
        start = time.time()

        try:
            # Build task description for FRIDAY
            task_description = (
                f"Complete the following Python function. "
                f"Return ONLY the function implementation, no explanations.\n\n"
                f"{prompt}"
            )

            # Call FRIDAY's cognitive pipeline
            from actions.cognitive_coder import cognitive_code
            output_path = str(RESULTS_DIR / f"humaneval_{entry_point}.py")
            params = {
                "action": "build",
                "description": task_description,
                "language": "python",
                "project_dir": "",
                "code": prompt,
                "output_path": output_path,
                "error_output": "",
            }
            raw_output = cognitive_code(params)

            # Read the actual generated code from the file
            code_file = Path(output_path)
            if code_file.exists():
                generated_code = code_file.read_text(encoding="utf-8")
            else:
                # Fallback: try the default Desktop path
                desktop_code = Path.home() / "Desktop" / "jarvis_code.py"
                if desktop_code.exists():
                    generated_code = desktop_code.read_text(encoding="utf-8")
                else:
                    generated_code = raw_output

            # Extract just the function body for HumanEval
            completion = extract_function_body(generated_code, prompt)

            elapsed = time.time() - start
            total_time += elapsed

            # Save prediction in official format
            prediction = {
                "task_id": task_id,
                "completion": completion,
            }
            with open(PREDICTIONS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(prediction, ensure_ascii=False) + "\n")

            print(f"  Generated {len(completion)} chars ({elapsed:.1f}s)")

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1

            # Save empty prediction on error
            prediction = {
                "task_id": task_id,
                "completion": "",
            }
            with open(PREDICTIONS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(prediction, ensure_ascii=False) + "\n")

            print(f"  ERROR: {e} ({elapsed:.1f}s)")

    # Run official evaluation
    print("\n" + "=" * 60)
    print("Running official HumanEval evaluation...")
    print("=" * 60)

    results = evaluate_functional_correctness(
        str(PREDICTIONS_FILE),
        k=[1],
        n_workers=1,
        timeout=10.0,
        ignore_incomplete=True,
    )

    print(f"\nResults:")
    print(f"  pass@1:  {results.get('pass@1', 0):.1%}")
    print(f"  pass@10: {results.get('pass@10', 0):.1%}")
    print(f"  pass@100: {results.get('pass@100', 0):.1%}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per task: {total_time/len(task_ids):.1f}s")

    # Save results
    results_file = RESULTS_DIR / "humaneval_results.json"
    results_data = {
        "benchmark": "humaneval",
        "tasks_total": len(task_ids),
        "pass_at_1": results.get("pass@1", 0),
        "pass_at_10": results.get("pass@10", 0),
        "pass_at_100": results.get("pass@100", 0),
        "total_time_s": round(total_time, 2),
        "avg_time_s": round(total_time / len(task_ids), 2),
        "errors": errors,
    }
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")
    print(f"\nResults saved: {results_file}")
    print(f"Predictions saved: {PREDICTIONS_FILE}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=1)
    args = parser.parse_args()

    run_humaneval(max_tasks=args.max_tasks, concurrency=args.concurrency)
