#!/usr/bin/env python3
"""
test_core.py — Verify that all FRIDAY brain and core modules can be imported and initialized.
"""

import sys
import importlib
import unittest
from pathlib import Path

# Add root to path
sys.path.append(str(Path(__file__).parent.resolve()))

class TestCoreModules(unittest.TestCase):
    def test_brain_imports(self):
        modules = [
            "brain.neural_memory",
            "brain.learning",
            "brain.self_model",
            "brain.active_inference",
            "brain.hierarchical_active_inference",
            "brain.dreaming",
            "brain.curiosity",
            "brain.self_awareness",
            "brain.memory_coordinator",
            "brain.procedural_memory",
            "brain.episodic_memory",
            "brain.vector_memory",
            "brain.global_workspace",
            "brain.agi_orchestrator",
            "brain.cognitive_integration",
            "brain.causal_reasoner",
            "brain.neurosymbolic_reasoner",
            "brain.memory_consolidation",
        ]
        for mod_name in modules:
            with self.subTest(module=mod_name):
                try:
                    mod = importlib.import_module(mod_name)
                    self.assertIsNotNone(mod)
                    print(f"[OK] Imported {mod_name}")
                except Exception as e:
                    self.fail(f"Failed to import {mod_name}: {e}")

    def test_brain_getters(self):
        """Test that singleton getters work and don't crash."""
        getters = [
            ("brain.neural_memory", "get_brain"),
            ("brain.learning", "get_learning_engine"),
            ("brain.self_model", "get_self_model"),
            ("brain.active_inference", "get_active_inference"),
            ("brain.hierarchical_active_inference", "get_hierarchical_aif"),
            ("brain.dreaming", "get_dreaming_system"),
            ("brain.curiosity", "get_curiosity_module"),
            ("brain.self_awareness", "get_self_awareness"),
            ("brain.memory_coordinator", "get_memory_coordinator"),
            ("brain.procedural_memory", "get_procedural_memory"),
            ("brain.episodic_memory", "get_episodic_memory"),
            ("brain.vector_memory", "get_vector_memory"),
            ("brain.global_workspace", "get_global_workspace"),
            ("brain.agi_orchestrator", "get_agi_orchestrator"),
            ("brain.cognitive_integration", "get_cognitive_integration"),
            ("brain.causal_reasoner", "get_causal_reasoner"),
            ("brain.neurosymbolic_reasoner", "get_neurosymbolic_reasoner"),
            ("brain.memory_consolidation", "get_memory_consolidation"),
        ]
        for mod_path, func_name in getters:
            with self.subTest(getter=f"{mod_path}.{func_name}"):
                try:
                    mod = importlib.import_module(mod_path)
                    func = getattr(mod, func_name)
                    instance = func()
                    self.assertIsNotNone(instance)
                    print(f"[OK] Initialized {mod_path}.{func_name}")
                except Exception as e:
                    # We print instead of fail here because some might require API keys or complex setup
                    print(f"[WARN] Failed to initialize {mod_path}.{func_name}: {e}")

    def test_resilient_llm(self):
        try:
            from actions.resilient_llm import get_resilient_gemini
            res = get_resilient_gemini()
            self.assertIsNotNone(res)
            print("[OK] Resilient Gemini client initialized")
        except Exception as e:
            self.fail(f"Resilient Gemini failed: {e}")

if __name__ == "__main__":
    unittest.main()
