#!/usr/bin/env python3
"""
run_mmlu.py — FRIDAY MMLU Benchmark
Runs FRIDAY's cognitive reasoning pipeline on MMLU (Massive Multitask Language Understanding).
57 subjects, 4-choice multiple choice, from high school to professional level.

Usage:
    python run_mmlu.py [--max_tasks N] [--subjects subject1,subject2]
"""
import json
import os
import random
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


def load_mmlu(max_tasks=100, seed=42):
    """Load MMLU questions from HuggingFace."""
    from datasets import load_dataset

    print("Loading MMLU dataset from HuggingFace...")
    ds = load_dataset("cais/mmlu", "all", split="validation")
    all_tasks = list(ds)

    random.seed(seed)
    random.shuffle(all_tasks)
    tasks = all_tasks[:max_tasks]

    questions = []
    for task in tasks:
        q = task["question"]
        choices = task["choices"]
        correct_idx = task["answer"]
        subject = task.get("subject", "unknown")

        labels = ["A", "B", "C", "D"]
        correct_label = labels[correct_idx]

        choice_text = "\n".join(f"  {l}) {c}" for l, c in zip(labels, choices))
        questions.append({
            "question": q,
            "choice_text": choice_text,
            "labels": labels,
            "correct_label": correct_label,
            "subject": subject,
        })

    return questions


def run_mmlu(max_tasks=100):
    """Run FRIDAY on MMLU questions."""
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

    questions = load_mmlu(max_tasks)
    print("=" * 60)
    print(f"FRIDAY MMLU Benchmark — {len(questions)} questions")
    print("=" * 60)

    correct = 0
    total = 0
    errors = 0
    total_time = 0
    results = []
    subject_stats = {}

    for i, task in enumerate(questions):
        q = task["question"]
        subject = task["subject"]
        print(f"\n[{i+1}/{len(questions)}] [{subject}] {q[:80]}...")
        start = time.time()

        try:
            # Stage 0: FRIDAY deep reasoning — with verification
            reasoning_context = ""
            pitfalls = []
            pipeline_engaged = False

            if re_engine:
                for reasoning_attempt in range(3):
                    reasoning = re_engine.reason_about_task(
                        goal=(
                            f"Answer this question:\n\n"
                            f"{q}\n\nChoices:\n{task['choice_text']}"
                        ),
                        context=f"Subject: {subject}. Select the correct answer. Return ONLY the letter ({', '.join(task['labels'])}).",
                        language="natural"
                    )
                    reasoning_context = reasoning.get("recommended_approach", "")
                    pitfalls = reasoning.get("potential_pitfalls", [])

                    # Verify reasoning actually produced output
                    if reasoning_context and len(reasoning_context) > 10 and "Error" not in reasoning_context:
                        pipeline_engaged = True
                        break
                    else:
                        print(f"  [FRIDAY] Reasoning attempt {reasoning_attempt+1} failed, retrying...")
                        time.sleep(3)

            if not pipeline_engaged:
                print(f"  [FRIDAY] WARNING: Reasoning pipeline NOT engaged, using raw Groq")

            # Answer selection with FRIDAY's reasoning context
            prompt = (
                f"You are answering a question on {subject}. Think carefully.\n\n"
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

            # Track per-subject
            if subject not in subject_stats:
                subject_stats[subject] = {"correct": 0, "total": 0}
            subject_stats[subject]["total"] += 1
            if is_correct:
                subject_stats[subject]["correct"] += 1

            status = "PASS" if is_correct else "FAIL"
            pipe_status = "FRIDAY" if pipeline_engaged else "RAW"
            print(f"  Predicted: {predicted} | Correct: {task['correct_label']} | {status} | {pipe_status} ({elapsed:.1f}s)")

            results.append({
                "question": q[:200],
                "subject": subject,
                "predicted": predicted,
                "actual": task["correct_label"],
                "correct": is_correct,
                "time": round(elapsed, 2),
                "pipeline_engaged": pipeline_engaged,
                "reasoning": reasoning_context[:200] if reasoning_context else "",
            })

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1
            total += 1
            print(f"  ERROR: {e} ({elapsed:.1f}s)")
            results.append({
                "question": q[:200],
                "subject": subject,
                "predicted": None,
                "actual": task["correct_label"],
                "correct": False,
                "error": str(e)[:200],
                "time": round(elapsed, 2),
            })

        # Incremental save
        partial = RESULTS_DIR / "mmlu_partial.json"
        partial.write_text(json.dumps({
            "correct": correct, "total": total, "errors": errors,
            "accuracy": round(correct / max(total, 1), 4),
            "results": results,
        }, indent=2), encoding="utf-8")

    # Final results
    accuracy = correct / total if total > 0 else 0
    engaged = sum(1 for r in results if r.get("pipeline_engaged"))
    engaged_correct = sum(1 for r in results if r.get("pipeline_engaged") and r.get("correct"))
    raw_count = total - engaged
    raw_correct = correct - engaged_correct

    print("\n" + "=" * 60)
    print("FRIDAY MMLU Results")
    print("=" * 60)
    print(f"  Overall Accuracy: {accuracy:.1%} ({correct}/{total})")
    print(f"  FRIDAY Pipeline Engaged: {engaged}/{total} ({engaged/total:.0%})")
    if engaged > 0:
        print(f"    FRIDAY accuracy: {engaged_correct/engaged:.1%} ({engaged_correct}/{engaged})")
    if raw_count > 0:
        print(f"    Raw Groq accuracy: {raw_correct/raw_count:.1%} ({raw_correct}/{raw_count})")
    print(f"  Errors: {errors}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per question: {total_time/max(total,1):.1f}s")

    # Per-subject breakdown
    print("\n  Per-subject breakdown:")
    for subj, stats in sorted(subject_stats.items()):
        subj_acc = stats["correct"] / stats["total"] if stats["total"] > 0 else 0
        print(f"    {subj}: {subj_acc:.0%} ({stats['correct']}/{stats['total']})")

    results_data = {
        "benchmark": "mmlu",
        "tasks_total": total,
        "correct": correct,
        "accuracy": round(accuracy, 4),
        "errors": errors,
        "total_time_s": round(total_time, 2),
        "avg_time_s": round(total_time / max(total, 1), 2),
        "backend": "groq",
        "pipeline": "friday_cognitive",
        "model": "llama-3.1-8b-instant",
        "pipeline_engaged_count": engaged,
        "pipeline_engaged_accuracy": round(engaged_correct / max(engaged, 1), 4),
        "subject_stats": {k: {"accuracy": round(v["correct"]/v["total"], 4), "correct": v["correct"], "total": v["total"]} for k, v in subject_stats.items()},
    }
    results_file = RESULTS_DIR / "mmlu_results.json"
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")
    details_file = RESULTS_DIR / "mmlu_details.json"
    details_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nResults: {results_file}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=100)
    args = parser.parse_args()
    run_mmlu(max_tasks=args.max_tasks)
