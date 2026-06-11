# -*- coding: utf-8 -*-
"""
resilient_llm.py — Multi-key resilience for Gemini API.
Cycles through available API keys on 429/Rate Limit errors.
"""

import json
import os
import time
import threading
from pathlib import Path
from typing import List, Optional, Callable, Any

from google import genai
from google.genai import types

BASE_DIR = Path(__file__).resolve().parent.parent
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

class ResilientGemini:
    def __init__(self):
        self._lock = threading.Lock()
        self._keys: List[str] = []
        self._current_index = 0
        self._load_keys()
        self._clients: List[genai.Client] = []
        self._init_clients()

    def _load_keys(self):
        try:
            if API_CONFIG_PATH.exists():
                data = json.loads(API_CONFIG_PATH.read_text(encoding="utf-8"))
                # Standard key
                primary = data.get("gemini_api_key") or data.get("google_api_key")
                if primary:
                    self._keys.append(primary)

                # Additional keys
                for i in range(1, 10):
                    k = data.get(f"gemini_api_key_{i}") or data.get(f"key_{i}")
                    if k and k not in self._keys:
                        self._keys.append(k)

            # Hardcoded keys from prompt
            for k in ["AIzaSyCXMg1BCLDE_WtTKI8JAzHKkRfrRqWAr44", "AIzaSyDhTUfrHwuzdOJSw16CgxnHG4hIFILu6Gw"]:
                if k not in self._keys:
                    self._keys.append(k)

        except Exception as e:
            print(f"[ResilientLLM] Error loading keys: {e}")

    def _init_clients(self):
        for key in self._keys:
            self._clients.append(genai.Client(api_key=key, http_options={"api_version": "v1beta"}))

    def get_client(self) -> genai.Client:
        with self._lock:
            if not self._clients:
                raise RuntimeError("No Gemini API keys available.")
            return self._clients[self._current_index]

    def cycle_key(self):
        with self._lock:
            if len(self._keys) > 1:
                self._current_index = (self._current_index + 1) % len(self._keys)
                print(f"[ResilientLLM] Cycled to key index {self._current_index}")
            else:
                print("[ResilientLLM] Only one key available, cannot cycle.")

    def generate_content(self, model: str, contents: Any, config: Optional[types.GenerateContentConfig] = None, **kwargs) -> Any:
        max_attempts = len(self._keys) * 2
        last_err = None
        for attempt in range(max_attempts):
            client = self.get_client()
            try:
                return client.models.generate_content(model=model, contents=contents, config=config, **kwargs)
            except Exception as e:
                last_err = e
                err_str = str(e).lower()
                if "429" in err_str or "resource_exhausted" in err_str or "rate limit" in err_str:
                    print(f"[ResilientLLM] Rate limit hit on key {self._current_index}. Cycling...")
                    self.cycle_key()
                    time.sleep(1)
                elif "api_key" in err_str or "invalid" in err_str:
                    print(f"[ResilientLLM] Invalid key at index {self._current_index}. Cycling...")
                    self.cycle_key()
                else:
                    raise e
        raise last_err or RuntimeError("Failed to generate content after cycling all keys.")

_resilient_gemini = None
_init_lock = threading.Lock()

def get_resilient_gemini() -> ResilientGemini:
    global _resilient_gemini
    if _resilient_gemini is None:
        with _init_lock:
            if _resilient_gemini is None:
                _resilient_gemini = ResilientGemini()
    return _resilient_gemini
