#!/usr/bin/env python3
"""
run_arc.py — FRIDAY ARC Benchmark
Runs FRIDAY's cognitive reasoning pipeline on AI2 ARC (science reasoning).
Uses Groq as LLM backend.

Usage:
    python run_arc.py [--max_tasks N] [--challenge]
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

RESULTS_DIR = Path(__file__).parent / "brain" / "benchmark_results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def run_arc(max_tasks: int = 50, use_challenge: bool = False):
    """Run FRIDAY on ARC questions."""
    from datasets import load_dataset

    subset = "ARC-Challenge" if use_challenge else "ARC-Easy"
    print(f"Loading {subset}...")
    ds = load_dataset("ai2_arc", subset, split="validation")
    tasks = list(ds)[:max_tasks]

    print("=" * 60)
    print(f"FRIDAY ARC Benchmark — {subset} — {len(tasks)} questions")
    print("=" * 60)

    # Verify Groq is available
    from brain.groq_client import groq_generate, get_groq_key
    if not get_groq_key():
        print("ERROR: No Groq API key. Add 'groq_api_key' to config/api_keys.json")
        return None

    # Quick Groq test
    test = groq_generate("Say OK", max_tokens=5)
    if "Error" in test:
        print(f"ERROR: Groq not working: {test}")
        return None
    print(f"Groq backend: OK ({test.strip()})")

    # Load FRIDAY reasoning engine
    re_engine = None
    try:
        from brain.code_reasoning_engine import get_code_reasoning_engine
        re_engine = get_code_reasoning_engine()
        print("FRIDAY reasoning engine: loaded")
    except Exception as e:
        print(f"Warning: Reasoning engine unavailable: {e}")

    correct = 0
    total = 0
    errors = 0
    total_time = 0
    results = []

    for i, task in enumerate(tasks):
        question = task["question"]
        choices = task["choices"]
        answer_key = task["answerKey"]

        # Format choices (HF format: dict with 'text' and 'label' lists)
        labels = choices["label"]
        texts = choices["text"]
        choice_text = "\n".join(f"  {l}) {t}" for l, t in zip(labels, texts))

        print(f"\n[{i+1}/{len(tasks)}] {question[:80]}...")
        start = time.time()

        try:
            # Use FRIDAY's cognitive pipeline for reasoning
            if re_engine:
                # Stage 0: Deep reasoning about the question
                reasoning = re_engine.reason_about_task(
                    goal=f"Answer this science question:\n{question}\n\nChoices:\n{choice_text}",
                    context="Select the correct answer. Return ONLY the letter (A, B, C, or D).",
                    language="natural"
                )
                approach = reasoning.get("recommended_approach", "")
                pitfalls = reasoning.get("potential_pitfalls", [])

                # Use reasoning context + Groq to get final answer
                prompt = (
                    f"You are answering a science reasoning question.\n\n"
                    f"Question: {question}\n\n"
                    f"Choices:\n{choice_text}\n\n"
                    f"Reasoning approach: {approach[:500]}\n"
                    f"Watch out for: {', '.join(pitfalls[:3])}\n\n"
                    f"Select the correct answer. Respond with ONLY the letter ({', '.join(labels)})."
                )
            else:
                # Fallback: direct Groq call
                prompt = (
                    f"Answer this science question. Respond with ONLY the letter ({', '.join(labels)}).\n\n"
                    f"Question: {question}\n\n"
                    f"Choices:\n{choice_text}\n\n"
                    f"Answer:"
                )

            response = groq_generate(prompt, max_tokens=10).strip()

            # Extract answer letter
            predicted = None
            for label in labels:
                if response.upper().startswith(label) or f" {label}" in response.upper() or f"({label})" in response.upper():
                    predicted = label
                    break
            if not predicted:
                # Try to find any single letter match
                for char in response.upper():
                    if char in labels:
                        predicted = char
                        break
            if not predicted:
                predicted = labels[0]  # Default to first choice

            elapsed = time.time() - start
            total_time += elapsed
            total += 1

            is_correct = predicted == answer_key
            if is_correct:
                correct += 1

            status = "PASS" if is_correct else "FAIL"
            print(f"  Predicted: {predicted} | Correct: {answer_key} | {status} ({elapsed:.1f}s)")

            result_entry = {
                "question": question[:200],
                "predicted": predicted,
                "actual": answer_key,
                "correct": is_correct,
                "time": round(elapsed, 2),
            }
            results.append(result_entry)

            # Incremental save
            partial_file = RESULTS_DIR / f"arc_{subset.lower()}_partial.json"
            partial_file.write_text(json.dumps(results, indent=2), encoding="utf-8")

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1
            total += 1
            print(f"  ERROR: {e} ({elapsed:.1f}s)")
            results.append({
                "question": question[:200],
                "predicted": None,
                "actual": answer_key,
                "correct": False,
                "error": str(e),
                "time": round(elapsed, 2),
            })

    # Results
    accuracy = correct / total if total > 0 else 0
    print("\n" + "=" * 60)
    print(f"FRIDAY ARC Results — {subset}")
    print("=" * 60)
    print(f"  Accuracy: {accuracy:.1%} ({correct}/{total})")
    print(f"  Errors: {errors}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per question: {total_time/max(total,1):.1f}s")

    # Save results
    results_data = {
        "benchmark": f"arc-{subset.lower()}",
        "tasks_total": total,
        "correct": correct,
        "accuracy": round(accuracy, 4),
        "errors": errors,
        "total_time_s": round(total_time, 2),
        "avg_time_s": round(total_time / max(total, 1), 2),
        "backend": "groq",
        "pipeline": "friday_cognitive",
    }
    results_file = RESULTS_DIR / f"arc_{subset.lower()}_results.json"
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")

    details_file = RESULTS_DIR / f"arc_{subset.lower()}_details.json"
    details_file.write_text(json.dumps(results, indent=2), encoding="utf-8")

    print(f"\nResults saved: {results_file}")
    print(f"Details saved: {details_file}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=50)
    parser.add_argument("--challenge", action="store_true")
    args = parser.parse_args()

    run_arc(max_tasks=args.max_tasks, use_challenge=args.challenge)
