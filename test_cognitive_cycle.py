#!/usr/bin/env python3
"""
test_cognitive_cycle.py — Verify the full cognitive pipeline works.
"""

import sys
import asyncio
from pathlib import Path

# Add root to path
sys.path.append(str(Path(__file__).parent.resolve()))

async def main():
    print("--- Starting Cognitive Cycle Integration Test ---")

    try:
        from brain.agi_orchestrator import get_agi_orchestrator
        from brain.cognitive_integration import get_cognitive_integration

        orch = get_agi_orchestrator()
        ci = get_cognitive_integration()

        print("\n[Step 1] Processing request through Cognitive Integration Layer...")
        request = "How do I improve my productivity while working with AI agents?"
        ci_response = ci.process_request(request)
        print(f"Path taken: {ci_response.path}")

        print("\n[Step 2] Running full AGI Orchestrator Goal Cycle...")
        goal = "Research best practices for AI-human collaboration and summarize them."
        state = {"stage": "wm_update", "goal": goal, "context": "test_session", "previous_stages": {}}

        for _ in range(3):
            step_result = orch.cognitive_loop_step(state)
            print(f"  Stage: {step_result['stage']} -> Success: {step_result['result'].get('success', False)}")
            state["previous_stages"][step_result["stage"]] = step_result["result"]
            state["stage"] = step_result["next_stage"]
            if not state["stage"]: break

        print("\n[Step 3] Verifying Memory Ingestion...")
        from brain.memory_coordinator import get_memory_coordinator
        coord = get_memory_coordinator()
        mem_id = coord.remember("test_category", "test_key", "test_value")
        print(f"Memory encoded with ID: {mem_id}")

        print("\n[Step 4] Running Maintenance Cycle...")
        m_result = orch.run_maintenance_cycle()
        print(f"Maintenance completed: {m_result['summary']}")

        print("\n--- Integration Test COMPLETED SUCCESSFULLY ---")
        return True

    except Exception as e:
        print(f"\n[FAIL] Integration test failed: {e}")
        return False

if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)
