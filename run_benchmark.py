#!/usr/bin/env python3
"""
run_benchmark.py — Run FRIDAY benchmarks with limited task set
Runs 20 SWE-bench + 20 GAIA Level 1 tasks to stay within API quotas.
"""
import asyncio
import os
import sys
import time
from pathlib import Path

# Fix Windows console encoding for emoji/unicode
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))

from brain.benchmark_runner import BenchmarkRunner


async def main():
    runner = BenchmarkRunner()

    print("=" * 60)
    print("FRIDAY Benchmark Run — Limited Task Set")
    print("=" * 60)

    # Load SWE-bench tasks (10 tasks to conserve API quota)
    print("\n[1/3] Loading SWE-bench Verified tasks...")
    swebench_tasks = runner.load_swebench_tasks(split="verified", max_tasks=10)
    print(f"  Loaded {len(swebench_tasks)} SWE-bench tasks")

    # GAIA is gated — skip it, focus on SWE-bench
    gaia_level1 = []

    # Run SWE-bench
    print("\n[3/3] Running SWE-bench benchmark...")
    print("-" * 40)

    if swebench_tasks:
        print(f"\n>>> SWE-bench ({len(swebench_tasks)} tasks, concurrency=1, timeout=600s)")
        swebench_run = await runner.run_benchmark(
            swebench_tasks,
            concurrency=1,
            timeout=600,
        )
        swebench_report = runner.generate_report(swebench_run)
        print(f"\n  SWE-bench Results:")
        print(f"    Passed: {swebench_run.tasks_passed}/{len(swebench_run.results)}")
        print(f"    Resolve Rate: {swebench_run.resolve_rate:.1%}")
        print(f"    Avg Duration: {swebench_run.avg_duration:.1f}s")

    # Generate markdown reports
    print("\n" + "=" * 60)
    print("Generating reports...")
    print("=" * 60)

    if swebench_tasks:
        md_report = runner.generate_markdown_report(swebench_run)
        report_path = Path(__file__).parent / "brain" / "benchmark_results" / "swebench_report.md"
        report_path.write_text(md_report, encoding="utf-8")
        print(f"\nSWE-bench report saved: {report_path}")
        # Print summary (avoid unicode issues on Windows)
        summary = swebench_report.get("summary", {})
        print(f"\n  Summary:")
        print(f"    Total tasks: {summary.get('tasks_total', 0)}")
        print(f"    Passed: {summary.get('tasks_passed', 0)}")
        print(f"    Failed: {summary.get('tasks_failed', 0)}")
        print(f"    Errors: {summary.get('tasks_error', 0)}")
        print(f"    Resolve Rate: {summary.get('resolve_rate', 0):.1%}")
        print(f"    Avg Duration: {summary.get('avg_duration_s', 0):.1f}s")

    print("\n" + "=" * 60)
    print("Benchmark run complete!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
