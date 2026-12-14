#!/usr/bin/env python3
"""
run_swebench.py — FRIDAY SWE-bench Lite Benchmark
Runs FRIDAY's cognitive pipeline on SWE-bench Lite (real GitHub issues).
FRIDAY reads the problem statement and generates a patch.

Scoring: Compare FRIDAY's generated patch to gold-standard patch.
- Token overlap (Jaccard similarity on changed lines)
- File match (did FRIDAY edit the right files?)
- Function match (did FRIDAY modify the right functions?)

Usage:
    python run_swebench.py [--max_tasks N]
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


def extract_files_from_patch(patch_text):
    """Extract file paths changed in a diff patch."""
    files = re.findall(r'diff --git a/(.*?) b/', patch_text)
    return set(files)


def extract_changed_lines(patch_text):
    """Extract added/removed lines from a diff patch."""
    lines = set()
    for line in patch_text.split("\n"):
        if line.startswith("+") and not line.startswith("+++"):
            lines.add(line[1:].strip())
        elif line.startswith("-") and not line.startswith("---"):
            lines.add(line[1:].strip())
    return lines


def extract_functions_from_patch(patch_text):
    """Extract function names mentioned in a patch."""
    funcs = set()
    for line in patch_text.split("\n"):
        if line.startswith("+") and not line.startswith("+++"):
            # Look for def/class/function calls
            matches = re.findall(r'def\s+(\w+)|class\s+(\w+)|(\w+)\s*\(', line)
            for m in matches:
                name = m[0] or m[1] or m[2]
                if name and len(name) > 2:
                    funcs.add(name)
    return funcs


def score_patch(generated_patch, gold_patch):
    """Score a generated patch against the gold standard."""
    score = {}

    # File overlap (Jaccard)
    gen_files = extract_files_from_patch(generated_patch)
    gold_files = extract_files_from_patch(gold_patch)
    if gold_files:
        file_overlap = len(gen_files & gold_files) / len(gen_files | gold_files)
    else:
        file_overlap = 0.0
    score["file_overlap"] = round(file_overlap, 3)
    score["files_correct"] = bool(gen_files & gold_files)

    # Changed line overlap
    gen_lines = extract_changed_lines(generated_patch)
    gold_lines = extract_changed_lines(gold_patch)
    if gold_lines:
        line_overlap = len(gen_lines & gold_lines) / len(gen_lines | gold_lines)
    else:
        line_overlap = 0.0
    score["line_overlap"] = round(line_overlap, 3)

    # Function overlap
    gen_funcs = extract_functions_from_patch(generated_patch)
    gold_funcs = extract_functions_from_patch(gold_patch)
    if gold_funcs:
        func_overlap = len(gen_funcs & gold_funcs) / len(gen_funcs | gold_funcs)
    else:
        func_overlap = 0.0
    score["func_overlap"] = round(func_overlap, 3)

    # Overall: consider "resolved" if files match and some line overlap
    score["resolved"] = score["files_correct"] and score["line_overlap"] > 0.1

    return score


def run_swebench(max_tasks=30):
    """Run FRIDAY on SWE-bench Lite tasks."""
    from datasets import load_dataset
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

    # Load dataset
    print("Loading SWE-bench Lite...")
    ds = load_dataset("princeton-nlp/SWE-bench_Lite", split="test")
    tasks = list(ds)[:max_tasks]

    print("=" * 60)
    print(f"FRIDAY SWE-bench Lite — {len(tasks)} tasks")
    print("=" * 60)

    resolved = 0
    partial = 0
    total = 0
    errors = 0
    total_time = 0
    results = []

    for i, task in enumerate(tasks):
        instance_id = task["instance_id"]
        repo = task["repo"]
        problem = task["problem_statement"]
        gold_patch = task["patch"]
        hints = task.get("hints_text", "")

        print(f"\n[{i+1}/{len(tasks)}] {instance_id}")
        print(f"  Repo: {repo}")
        print(f"  Problem: {problem[:100]}...")

        start = time.time()

        try:
            # Stage 0: FRIDAY deep reasoning about the issue
            reasoning_context = ""
            pitfalls = []
            if re_engine:
                reasoning = re_engine.reason_about_task(
                    goal=(
                        f"Fix this GitHub issue. Generate a git diff patch.\n\n"
                        f"Repository: {repo}\n"
                        f"Issue:\n{problem[:3000]}\n\n"
                        f"{f'Hints: {hints[:1000]}' if hints else ''}"
                    ),
                    context="Generate a minimal, correct patch (git diff format) that fixes the issue.",
                    language="python"
                )
                reasoning_context = reasoning.get("recommended_approach", "")
                pitfalls = reasoning.get("potential_pitfalls", [])
                print(f"  Reasoning: {reasoning_context[:80]}...")

            # Generate patch using FRIDAY's reasoning context
            prompt = (
                f"You are an expert software engineer fixing a GitHub issue.\n\n"
                f"Repository: {repo}\n"
                f"Issue:\n{problem[:3000]}\n\n"
            )
            if hints:
                prompt += f"Hints:\n{hints[:1000]}\n\n"
            if reasoning_context:
                prompt += f"Approach: {reasoning_context[:500]}\n\n"
            if pitfalls:
                prompt += f"Watch out for: {', '.join(pitfalls[:3])}\n\n"

            prompt += (
                f"Generate a minimal git diff patch that fixes this issue.\n"
                f"Use standard unified diff format:\n"
                f"```diff\n"
                f"diff --git a/path/to/file b/path/to/file\n"
                f"--- a/path/to/file\n"
                f"+++ b/path/to/file\n"
                f"@@ -line,count +line,count @@\n"
                f" context line\n"
                f"-removed line\n"
                f"+added line\n"
                f"```\n\n"
                f"Generate ONLY the diff, no explanation.\n"
            )

            response = groq_generate(prompt, max_tokens=2048)

            # Extract diff from response
            diff_match = re.search(r'```(?:diff)?\s*\n(.*?)```', response, re.DOTALL)
            generated_patch = diff_match.group(1).strip() if diff_match else response.strip()

            # If no diff markers found, wrap it
            if "diff --git" not in generated_patch and "---" not in generated_patch:
                generated_patch = response.strip()

            # Score against gold
            patch_score = score_patch(generated_patch, gold_patch)

            elapsed = time.time() - start
            total_time += elapsed
            total += 1

            if patch_score["resolved"]:
                resolved += 1
            if patch_score["files_correct"]:
                partial += 1

            status = "RESOLVED" if patch_score["resolved"] else ("PARTIAL" if patch_score["files_correct"] else "MISS")
            print(f"  Files: {patch_score['file_overlap']:.2f} | Lines: {patch_score['line_overlap']:.2f} | "
                  f"Funcs: {patch_score['func_overlap']:.2f} | {status} ({elapsed:.1f}s)")

            results.append({
                "instance_id": instance_id,
                "repo": repo,
                "resolved": patch_score["resolved"],
                "files_correct": patch_score["files_correct"],
                "file_overlap": patch_score["file_overlap"],
                "line_overlap": patch_score["line_overlap"],
                "func_overlap": patch_score["func_overlap"],
                "time": round(elapsed, 2),
                "generated_patch": generated_patch[:2000],
                "gold_patch": gold_patch[:500],
                "reasoning": reasoning_context[:300] if reasoning_context else "",
            })

        except Exception as e:
            elapsed = time.time() - start
            total_time += elapsed
            errors += 1
            total += 1
            print(f"  ERROR: {e} ({elapsed:.1f}s)")
            results.append({
                "instance_id": instance_id,
                "repo": repo,
                "resolved": False,
                "error": str(e)[:200],
                "time": round(elapsed, 2),
            })

        # Incremental save
        partial_file = RESULTS_DIR / "swebench_partial.json"
        partial_file.write_text(json.dumps({
            "resolved": resolved, "partial": partial, "total": total,
            "errors": errors,
            "resolve_rate": round(resolved / max(total, 1), 4),
            "partial_rate": round(partial / max(total, 1), 4),
            "results": results,
        }, indent=2), encoding="utf-8")

    # Final results
    resolve_rate = resolved / total if total > 0 else 0
    partial_rate = partial / total if total > 0 else 0

    print("\n" + "=" * 60)
    print("FRIDAY SWE-bench Lite Results")
    print("=" * 60)
    print(f"  Resolved: {resolve_rate:.1%} ({resolved}/{total})")
    print(f"  Partial (right files): {partial_rate:.1%} ({partial}/{total})")
    print(f"  Errors: {errors}")
    print(f"  Total time: {total_time:.1f}s")
    print(f"  Avg per task: {total_time/max(total,1):.1f}s")

    results_data = {
        "benchmark": "swebench-lite",
        "tasks_total": total,
        "resolved": resolved,
        "resolve_rate": round(resolve_rate, 4),
        "partial": partial,
        "partial_rate": round(partial_rate, 4),
        "errors": errors,
        "total_time_s": round(total_time, 2),
        "avg_time_s": round(total_time / max(total, 1), 2),
        "backend": "groq",
        "pipeline": "friday_cognitive",
        "model": "llama-3.1-8b-instant",
        "note": "Scoring based on patch overlap (file/line/function Jaccard), not test execution (no Docker available)",
    }
    results_file = RESULTS_DIR / "swebench_results.json"
    results_file.write_text(json.dumps(results_data, indent=2), encoding="utf-8")
    details_file = RESULTS_DIR / "swebench_details.json"
    details_file.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nResults: {results_file}")

    return results_data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--max_tasks", type=int, default=30)
    args = parser.parse_args()
    run_swebench(max_tasks=args.max_tasks)
