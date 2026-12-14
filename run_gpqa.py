#!/usr/bin/env python3
"""
run_gpqa.py — FRIDAY GPQA Benchmark
Runs FRIDAY's cognitive reasoning pipeline on GPQA (Graduate-Level Google-Proof QA).
PhD-level science questions, 4-choice multiple choice.

Usage:
    python run_gpqa.py [--max_tasks N]
"""
import csv
import json
import os
import random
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
GPQA_CSV = Path(__file__).parent / "data" / "GPQA" / "dataset" / "gpqa_main.csv"


def load_gpqa(max_tasks=50, seed=42):
    """Load GPQA questions and shuffle answer choices."""
    with open(GPQA_CSV, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    random.seed(seed)
    questions = []
    for row in rows:
        q = row["Question"]
        correct = row["Correct Answer"]
        incorrect = [row["Incorrect Answer 1"], row["Incorrect Answer 2"], row["Incorrect Answer 3"]]
        domain = row.get("High-level domain", "")
        subdomain = row.get("Subdomain", "")

        # Shuffle choices
        choices = [correct] + incorrect
        random.shuffle(choices)
        labels = ["A", "B", "C", "D"]
        correct_label = labels[choices.index(correct)]

        choice_text = "\n".join(f"  {l}) {c}" for l, c in zip(labels, choices))
        questions.append({
            "question": q,
            "choice_text": choice_text,
            "labels": labels,
            "correct_label": correct_label,
            "correct_answer": correct,
            "domain": domain,
            "subdomain": subdomain,
        })

    return questions[:max_tasks]


def run_gpqa(max_tasks=50):
    """Run FRIDAY on GPQA questions."""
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

    questions = load_gpqa(max_tasks)
    print("=" * 60)
    print(f"FRIDAY GPQA Benchmark — {len(questions)} questions")
    print("=" * 60)

    correct = 0
    total = 0
    errors = 0
    total_time = 0
    results = []

    for i, task in enumerate(questions):
        q = task["question"]
        print(f"\n[{i+1}/{len(questions)}] {q[:80]}... [{task['domain']}]")
        start = time.time()

        try:
            # Stage 0: FRIDAY deep reasoning
            reasoning_context = ""
            if re_engine:
                reasoning = re_engine.reason_about_task(
                    goal=(
                        f"Answer this graduate-level science question:\n\n"
                        f"{q}\n\nChoices:\n{task['choice_text']}"
                    ),
                    context=f"Domain: {task['domain']}. Select the correct answer. Return ONLY the letter ({', '.join(task['labels'])}).",
                    language="natural"
                )
                reasoning_context = reasoning.get("recommended_approach", "")
                pitfalls = reasoning.get("potential_pitfalls", [])

            # Answer selection with FRIDAY's reasoning context
            prompt = (
                f"You are answering a graduate-level science question. Think carefully.\n\n"
                f"Question: {q}\n\n"
                f"Choices:\n{task['choice_text']}\n\n"
            )
            if reasoning_context:
                prompt += f"Reasoning approach: {reasoning_context[:500]}\n"
            if pitfalls:
                prompt += f"Watch out for: {', '.join(pitfalls[:3])}\n"
            prompt += f"\nSelect the correct answer. Respond with ONLY the letter ({', '.join(task['labels'])})."

            response = groq_generate(prompt, max_tokens=10).strip()

            # Extract answer
            predicted = None
            for label in task["labels"]:
                if response.upper().startswith(label) or f" {label}" in response.upper() or f"({label})" in response.upper():
                    predicted = label
                    break
            if not predicted:
                for char in response.upper():
                    if char in task["labels"]:
                        predicted = char
                        break
            if not predicted:
                predicted = task["labels"][0]

            elapsed = time.time() - start
            total_time += elapsed
            total += 1

            is_correct = predicted == task["correct_label"]
            if is_correct:
                correct += 1

            status = "PASS" if is_correct else "FAIL"
            print(f"  Predicted: {predicted} | Correct: {task['correct_label']} | {status} ({elapsed:.1f}s)")

            results.append({
                "question": q[:200],
                "domain": task["domain"],
                "predicted": predicted,
                "actual": task["correct_label"],
                "correct": is_correct,
                "time": round(elapsed, 2),
            })

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1
            total += 1
            print(f"  ERROR: {e} ({elapsed:.1f}s)")
            results.append({
                "question": q[:200],
                "domain": task["domain"],
                "predicted": None,
                "actual": task["correct_label"],
                "correct": False,
                "error": str(e)[:200],
                "time": round(elapsed, 2),
            })

        # Incremental save
        partial = RESULTS_DIR / "gpqa_partial.json"
        partial.write_text(json.dumps({
            "correct": correct, "total": total, "errors": errors,
            "accuracy": round(correct / max(total, 1), 4),
            "results": results,
        }, indent=2), encoding="utf-8")

    # Final results
    accuracy = correct / total if total > 0 else 0
    print("\n" + "=" * 60)
    print("FRIDAY GPQA Results")
    print("=" * 60)
    print(f"  Accuracy: {accuracy:.1%} ({correct}/{total})")
    print(f"  Errors: {errors}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per question: {total_time/max(total,1):.1f}s")

    results_data = {
        "benchmark": "gpqa",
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
    results_file = RESULTS_DIR / "gpqa_results.json"
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")
    details_file = RESULTS_DIR / "gpqa_details.json"
    details_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nResults: {results_file}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=50)
    args = parser.parse_args()
    run_gpqa(max_tasks=args.max_tasks)
