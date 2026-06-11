#!/usr/bin/env python3
"""
verify_install.py — Verify all required dependencies are installed.
"""

import sys
import importlib
from pathlib import Path

def check_package(name, import_name=None):
    import_name = import_name or name
    try:
        importlib.import_module(import_name)
        return True, "Installed"
    except ImportError:
        return False, "MISSING"

def main():
    packages = [
        ("google-genai", "google.genai"),
        ("openai", "openai"),
        ("langchain", "langchain"),
        ("tiktoken", "tiktoken"),
        ("huggingface_hub", "huggingface_hub"),
        ("sentence-transformers", "sentence_transformers"),
        ("numpy", "numpy"),
        ("pillow", "PIL"),
        ("mss", "mss"),
        ("cv2", "cv2"),
        ("requests", "requests"),
        ("httpx", "httpx"),
        ("fastapi", "fastapi"),
        ("uvicorn", "uvicorn"),
        ("pydantic", "pydantic"),
        ("rich", "rich"),
        ("tqdm", "tqdm"),
        ("duckduckgo-search", "duckduckgo_search"),
        ("playwright", "playwright"),
    ]

    print(f"{'Package':<25} | {'Status':<10}")
    print("-" * 40)

    missing = 0
    for pkg_name, imp_name in packages:
        ok, status = check_package(pkg_name, imp_name)
        print(f"{pkg_name:<25} | {status:<10}")
        if not ok:
            missing += 1

    print("-" * 40)
    if missing == 0:
        print("All core dependencies verified.")
    else:
        print(f"Warning: {missing} core dependencies are missing.")

if __name__ == "__main__":
    main()
