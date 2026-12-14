#!/usr/bin/env python3
"""
run_arc_agi.py — FRIDAY ARC-AGI Benchmark
Runs FRIDAY's cognitive pipeline on Chollet's ARC-AGI (abstract reasoning).
FRIDAY reasons about grid patterns and generates Python transformation code.

Usage:
    python run_arc_agi.py [--max_tasks N]
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))

RESULTS_DIR = Path(__file__).parent / "brain" / "benchmark_results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
ARC_DATA = Path(__file__).parent / "data" / "ARC" / "data"


def grid_to_str(grid):
    """Convert a grid to a readable string representation."""
    rows = []
    for row in grid:
        rows.append(" ".join(str(c) for c in row))
    return "\n".join(rows)


def grid_to_compact(grid):
    """Convert grid to compact representation."""
    return "[" + ",".join("[" + ",".join(str(c) for c in row) + "]" for row in grid) + "]"


def grids_match(predicted, expected):
    """Check if two grids are identical."""
    if len(predicted) != len(expected):
        return False
    for p_row, e_row in zip(predicted, expected):
        if len(p_row) != len(e_row):
            return False
        for p, e in zip(p_row, e_row):
            if p != e:
                return False
    return True


def run_arc_agi(max_tasks: int = 50):
    """Run FRIDAY on ARC-AGI evaluation tasks."""
    from brain.groq_client import groq_generate, get_groq_key

    if not get_groq_key():
        print("ERROR: No Groq API key.")
        return None

    # Verify Groq works
    test = groq_generate("Say OK", max_tokens=5)
    if "Error" in test:
        print(f"ERROR: Groq not working: {test}")
        return None
    print(f"Groq backend: OK")

    # Load FRIDAY reasoning engine
    re_engine = None
    try:
        from brain.code_reasoning_engine import get_code_reasoning_engine
        re_engine = get_code_reasoning_engine()
        print("FRIDAY reasoning engine: loaded")
    except Exception as e:
        print(f"Warning: Reasoning engine unavailable: {e}")

    # Load evaluation tasks
    eval_dir = ARC_DATA / "evaluation"
    task_files = sorted(eval_dir.glob("*.json"))[:max_tasks]

    print("=" * 60)
    print(f"FRIDAY ARC-AGI Benchmark — {len(task_files)} tasks")
    print("=" * 60)

    correct = 0
    total = 0
    errors = 0
    total_time = 0
    results = []

    for i, task_file in enumerate(task_files):
        task_id = task_file.stem
        with open(task_file, encoding="utf-8") as f:
            task = json.load(f)

        train_examples = task["train"]
        test_examples = task["test"]
        test_input = test_examples[0]["input"]
        test_expected = test_examples[0]["output"]

        print(f"\n[{i+1}/{len(task_files)}] {task_id}")
        start = time.time()

        try:
            # Format training examples for FRIDAY
            examples_text = ""
            for j, ex in enumerate(train_examples):
                examples_text += (
                    f"\nExample {j+1}:\n"
                    f"Input ({len(ex['input'])}x{len(ex['input'][0])}):\n"
                    f"{grid_to_str(ex['input'])}\n"
                    f"Output ({len(ex['output'])}x{len(ex['output'][0])}):\n"
                    f"{grid_to_str(ex['output'])}\n"
                )

            test_text = grid_to_str(test_input)

            # Stage 0: FRIDAY deep reasoning about the pattern
            reasoning_context = ""
            if re_engine:
                reasoning = re_engine.reason_about_task(
                    goal=(
                        f"Analyze these grid transformation examples and identify the pattern.\n"
                        f"{examples_text}\n"
                        f"What is the transformation rule? How does the input become the output?"
                    ),
                    context="This is a visual pattern recognition task. Grids use digits 0-9 where each digit represents a color.",
                    language="python"
                )
                reasoning_context = reasoning.get("recommended_approach", "")
                pitfalls = reasoning.get("potential_pitfalls", [])
                print(f"  Reasoning: {reasoning_context[:100]}...")

            # Stage 1: Generate Python transformation code using FRIDAY's pipeline
            prompt = (
                f"You are solving a grid transformation puzzle.\n\n"
                f"Training examples:\n{examples_text}\n"
                f"Test input ({len(test_input)}x{len(test_input[0])}):\n{test_text}\n\n"
                f"{'FRIDAY reasoning: ' + reasoning_context[:500] if reasoning_context else ''}\n\n"
                f"Write a Python function `transform(grid)` that takes a 2D list of integers "
                f"and returns the transformed 2D list. The function must work for ALL training examples above.\n\n"
                f"Think step by step:\n"
                f"1. What changes between input and output in each example?\n"
                f"2. What is the consistent rule?\n"
                f"3. Implement that rule as Python code.\n\n"
                f"Return ONLY the Python function, no explanation.\n\n"
                f"```python\n"
                f"def transform(grid):\n"
            )

            code_response = groq_generate(prompt, max_tokens=2048)

            # Extract the transform function
            import re
            code_blocks = re.findall(r'```(?:python)?\s*\n(.*?)```', code_response, re.DOTALL)
            if code_blocks:
                code = max(code_blocks, key=len)
            else:
                # Try to extract function directly
                func_match = re.search(r'(def transform\(.*?\n(?:    .*\n)*)', code_response, re.DOTALL)
                code = func_match.group(1) if func_match else code_response

            # Clean code: remove markdown artifacts, leading/trailing junk
            code = code.strip()
            if not code.startswith("def "):
                # Try to find the function definition
                idx = code.find("def transform(")
                if idx >= 0:
                    code = code[idx:]

            # Execute the transform function on test input
            local_ns = {}
            try:
                exec(code, local_ns)
            except SyntaxError:
                # Try to fix common issues: missing indentation, trailing text
                lines = code.split("\n")
                clean_lines = []
                for line in lines:
                    if line.strip().startswith("#") or line.strip().startswith("```"):
                        continue
                    clean_lines.append(line)
                code = "\n".join(clean_lines)
                exec(code, local_ns)
            transform_fn = local_ns.get("transform")

            if transform_fn:
                predicted_output = transform_fn(test_input)
                is_correct = grids_match(predicted_output, test_expected)

                if is_correct:
                    correct += 1
                    print(f"  CORRECT ({len(predicted_output)}x{len(predicted_output[0])})")
                else:
                    print(f"  WRONG (predicted {len(predicted_output)}x{len(predicted_output[0])}, "
                          f"expected {len(test_expected)}x{len(test_expected[0])})")
            else:
                is_correct = False
                print(f"  ERROR: No transform function in generated code")

            elapsed = time.time() - start
            total_time += elapsed
            total += 1

            results.append({
                "task_id": task_id,
                "correct": is_correct,
                "time": round(elapsed, 2),
                "code_length": len(code),
                "grid_size": f"{len(test_input)}x{len(test_input[0])}",
            })

            status = "PASS" if is_correct else "FAIL"
            print(f"  {status} ({elapsed:.1f}s)")

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1
            total += 1
            print(f"  ERROR: {e} ({elapsed:.1f}s)")
            results.append({
                "task_id": task_id,
                "correct": False,
                "error": str(e)[:200],
                "time": round(elapsed, 2),
            })

        # Incremental save
        partial_file = RESULTS_DIR / "arc_agi_partial.json"
        partial_file.write_text(json.dumps({
            "correct": correct,
            "total": total,
            "errors": errors,
            "accuracy": round(correct / max(total, 1), 4),
            "results": results,
        }, indent=2), encoding="utf-8")

    # Final results
    accuracy = correct / total if total > 0 else 0
    print("\n" + "=" * 60)
    print("FRIDAY ARC-AGI Results")
    print("=" * 60)
    print(f"  Accuracy: {accuracy:.1%} ({correct}/{total})")
    print(f"  Errors: {errors}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per task: {total_time/max(total,1):.1f}s")

    # Save final results
    results_data = {
        "benchmark": "arc-agi",
        "tasks_total": total,
        "correct": correct,
        "accuracy": round(accuracy, 4),
        "errors": errors,
        "total_time_s": round(total_time, 2),
        "avg_time_s": round(total_time / max(total, 1), 2),
        "backend": "groq",
        "pipeline": "friday_cognitive",
        "model": "llama-3.1-8b-instant",
    }
    results_file = RESULTS_DIR / "arc_agi_results.json"
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")

    details_file = RESULTS_DIR / "arc_agi_details.json"
    details_file.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print(f"\nResults saved: {results_file}")
    print(f"Details saved: {details_file}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=50)
    args = parser.parse_args()

    run_arc_agi(max_tasks=args.max_tasks)
