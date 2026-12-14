"""
brain/api_key_rotator.py — Shared API Key Rotation with Rate Limiting
Round-robin across 5 Gemini keys, enforces 3.5s between calls.
"""
import json
import threading
import time
from pathlib import Path

CONFIG_PATH = Path(__file__).parent.parent / "config" / "api_keys.json"

_keys = []
_idx = 0
_lock = threading.Lock()
_CALL_INTERVAL = 3.5
_last_call_time = 0.0
_rate_lock = threading.Lock()


def load_keys():
    global _keys
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        _keys = [data["gemini_api_key"]]
        for i in range(2, 10):
            k = data.get(f"gemini_api_key{i}")
            if k:
                _keys.append(k)
    except Exception:
        _keys = []


def get_next_key() -> str:
    global _idx, _last_call_time
    with _lock:
        if not _keys:
            load_keys()
        if not _keys:
            return ""
        key = _keys[_idx % len(_keys)]
        _idx += 1
    with _rate_lock:
        now = time.time()
        elapsed = now - _last_call_time
        if elapsed < _CALL_INTERVAL:
            time.sleep(_CALL_INTERVAL - elapsed)
        _last_call_time = time.time()
    return key


def get_key_count() -> int:
    if not _keys:
        load_keys()
    return len(_keys)


load_keys()
