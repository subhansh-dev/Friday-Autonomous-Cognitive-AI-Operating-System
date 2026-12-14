"""
brain/groq_client.py — Groq API integration for FRIDAY
Free, fast cloud inference. OpenAI-compatible API.
Get a free key at: https://console.groq.com
"""
import json
import threading
import time
from pathlib import Path

CONFIG_PATH = Path(__file__).parent.parent / "config" / "api_keys.json"

# Rate limiting — per-key tracking
_CALL_INTERVAL = 2.0  # 2s between calls per key
_last_call_times = {}  # key_index -> last call time
_rate_lock = threading.Lock()
_key_index = 0  # round-robin counter

# Default model - 8B instant has much higher free-tier limits
DEFAULT_MODEL = "llama-3.1-8b-instant"


def _get_all_keys() -> list:
    """Load all Groq API keys from config."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        keys = []
        key = data.get("groq_api_key", "")
        if key:
            keys.append(key)
        key2 = data.get("groq_api_key2", "")
        if key2:
            keys.append(key2)
        return keys
    except Exception:
        return []


def get_groq_key() -> str:
    """Return the first available Groq key (for backward compat)."""
    keys = _get_all_keys()
    return keys[0] if keys else ""


def _get_next_key() -> str:
    """Get the next key using round-robin, respecting per-key rate limits."""
    global _key_index
    keys = _get_all_keys()
    if not keys:
        return ""

    with _rate_lock:
        key_idx = _key_index % len(keys)
        _key_index += 1

        # Per-key rate limiting
        now = time.time()
        last = _last_call_times.get(key_idx, 0.0)
        elapsed = now - last
        if elapsed < _CALL_INTERVAL:
            time.sleep(_CALL_INTERVAL - elapsed)
        _last_call_times[key_idx] = time.time()

    return keys[key_idx]


def groq_generate(prompt: str, system: str = "", model: str = "", max_tokens: int = 4096) -> str:
    """Call Groq API with round-robin keys and retry on 429."""
    keys = _get_all_keys()
    if not keys:
        return "Error: No Groq API key. Add 'groq_api_key' to config/api_keys.json"

    for attempt in range(6):
        key = _get_next_key()

        try:
            from openai import OpenAI
            client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=key)

            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})

            resp = client.chat.completions.create(
                model=model or DEFAULT_MODEL,
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.3,
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            err = str(e)
            if "429" in err or "rate" in err.lower():
                wait = 8 * (attempt + 1)
                print(f"  [Groq] Rate limited (key ...{key[-6:]}), waiting {wait}s (attempt {attempt+1}/6)")
                time.sleep(wait)
                continue
            return f"Groq Error: {e}"
    return "Groq Error: Rate limit exceeded after 6 retries"
