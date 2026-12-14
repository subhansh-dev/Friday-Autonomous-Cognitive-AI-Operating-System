#!/usr/bin/env python3
"""
run_gsm8k.py — FRIDAY GSM8K Benchmark
Runs FRIDAY's cognitive reasoning pipeline on GSM8K (Grade School Math 8K).
8.5K math word problems requiring 2-8 steps of reasoning.

Usage:
    python run_gsm8k.py [--max_tasks N]
"""
import json
import os
import re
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

RESULTS_DIR = Path(__file__).parent / "brain" / "benchmark_results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def extract_final_answer(text):
    """Extract the final numerical answer from GSM8K format (#### number)."""
    # Look for #### pattern first (GSM8K standard)
    match = re.search(r'####\s*([\-]?[\d,]+\.?\d*)', text)
    if match:
        return match.group(1).replace(",", "").strip()
    # Look for "the answer is X" pattern
    match = re.search(r'(?:the answer is|answer:|final answer:)\s*([\-]?[\d,]+\.?\d*)', text, re.IGNORECASE)
    if match:
        return match.group(1).replace(",", "").strip()
    # Look for last number in text
    numbers = re.findall(r'[\-]?\d+\.?\d*', text)
    if numbers:
        return numbers[-1]
    return None


def load_gsm8k(max_tasks=100):
    """Load GSM8K questions from HuggingFace."""
    from datasets import load_dataset

    print("Loading GSM8K dataset from HuggingFace...")
    ds = load_dataset("openai/gsm8k", "main", split="test")
    tasks = list(ds)[:max_tasks]

    questions = []
    for task in tasks:
        q = task["question"]
        answer = task["answer"]
        # Extract gold answer from #### format
        gold_answer = extract_final_answer(answer)

        questions.append({
            "question": q,
            "gold_answer": gold_answer,
            "full_answer": answer,
        })

    return questions


def run_gsm8k(max_tasks=100, resume=True):
    """Run FRIDAY on GSM8K questions."""
    from brain.groq_client import groq_generate, get_groq_key

    if not get_groq_key():
        print("ERROR: No Groq API key.")
        return None

    # Verify Groq
    test = groq_generate("Say OK", max_tokens=5)
    if "Error" in test:
        print(f"ERROR: Groq not working: {test}")
        return None
    print("Groq backend: OK")

    # Load FRIDAY reasoning engine
    re_engine = None
    try:
        from brain.code_reasoning_engine import get_code_reasoning_engine
        re_engine = get_code_reasoning_engine()
        print("FRIDAY reasoning engine: loaded")
    except Exception as e:
        print(f"Warning: Reasoning engine unavailable: {e}")

    questions = load_gsm8k(max_tasks)

    # Resume from partial results if available
    correct = 0
    total = 0
    errors = 0
    total_time = 0
    results = []
    start_index = 0

    partial_path = RESULTS_DIR / "gsm8k_partial.json"
    if resume and partial_path.exists():
        try:
            partial_data = json.loads(partial_path.read_text(encoding="utf-8"))
            prev_results = partial_data.get("results", [])
            if prev_results:
                correct = partial_data.get("correct", 0)
                total = partial_data.get("total", 0)
                errors = partial_data.get("errors", 0)
                total_time = sum(r.get("time", 0) for r in prev_results)
                results = prev_results
                start_index = len(prev_results)
                print(f"Resuming from question {start_index + 1} (prev: {correct}/{total} = {correct/max(total,1):.1%})")
        except Exception as e:
            print(f"Warning: Could not load partial results: {e}")

    print("=" * 60)
    print(f"FRIDAY GSM8K Benchmark — {len(questions)} questions (starting at {start_index + 1})")
    print("=" * 60)

    for i, task in enumerate(questions[start_index:], start=start_index):
        q = task["question"]
        print(f"\n[{i+1}/{len(questions)}] {q[:80]}...")
        start = time.time()

        try:
            # Stage 0: FRIDAY deep reasoning
            reasoning_context = ""
            pitfalls = []
            if re_engine:
                reasoning = re_engine.reason_about_task(
                    goal=(
                        f"Solve this math word problem step by step:\n\n"
                        f"{q}"
                    ),
                    context="Solve step by step. Show your work. End with '#### <number>' for the final answer.",
                    language="natural"
                )
                reasoning_context = reasoning.get("recommended_approach", "")
                pitfalls = reasoning.get("potential_pitfalls", [])

            # Solve with FRIDAY's reasoning context
            prompt = (
                f"Solve this math word problem step by step.\n\n"
                f"Problem: {q}\n\n"
            )
            if reasoning_context:
                prompt += f"Approach: {reasoning_context[:500]}\n"
            if pitfalls:
                prompt += f"Watch out for: {', '.join(pitfalls[:3])}\n"
            prompt += (
                f"\nSolve step by step, showing your work.\n"
                f"End your response with '#### <number>' where <number> is the final numerical answer.\n"
            )

            response = groq_generate(prompt, max_tokens=1024).strip()

            # Extract predicted answer
            predicted = extract_final_answer(response)
            gold = task["gold_answer"]

            elapsed = time.time() - start
            total_time += elapsed
            total += 1

            is_correct = False
            if predicted is not None and gold is not None:
                try:
                    is_correct = abs(float(predicted) - float(gold)) < 0.01
                except (ValueError, TypeError):
                    is_correct = predicted.strip() == gold.strip()

            if is_correct:
                correct += 1

            status = "PASS" if is_correct else "FAIL"
            print(f"  Predicted: {predicted} | Gold: {gold} | {status} ({elapsed:.1f}s)")

            results.append({
                "question": q[:200],
                "predicted": predicted,
                "gold": gold,
                "correct": is_correct,
                "time": round(elapsed, 2),
                "response_snippet": response[:300],
            })

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1
            total += 1
            print(f"  ERROR: {e} ({elapsed:.1f}s)")
            results.append({
                "question": q[:200],
                "predicted": None,
                "gold": task["gold_answer"],
                "correct": False,
                "error": str(e)[:200],
                "time": round(elapsed, 2),
            })

        # Incremental save
        partial = RESULTS_DIR / "gsm8k_partial.json"
        partial.write_text(json.dumps({
            "correct": correct, "total": total, "errors": errors,
            "accuracy": round(correct / max(total, 1), 4),
            "results": results,
        }, indent=2), encoding="utf-8")

    # Final results
    accuracy = correct / total if total > 0 else 0
    print("\n" + "=" * 60)
    print("FRIDAY GSM8K Results")
    print("=" * 60)
    print(f"  Accuracy: {accuracy:.1%} ({correct}/{total})")
    print(f"  Errors: {errors}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per question: {total_time/max(total,1):.1f}s")

    results_data = {
        "benchmark": "gsm8k",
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
    results_file = RESULTS_DIR / "gsm8k_results.json"
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")
    details_file = RESULTS_DIR / "gsm8k_details.json"
    details_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nResults: {results_file}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=100)
    parser.add_argument("--no-resume", action="store_true", help="Start fresh instead of resuming")
    args = parser.parse_args()
    run_gsm8k(max_tasks=args.max_tasks, resume=not args.no_resume)
