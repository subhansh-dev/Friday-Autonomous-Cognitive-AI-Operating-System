# -*- coding: utf-8 -*-
"""
rate_limiter.py — FRIDAY API Rate Limiter & Request Optimizer
==============================================================
Prevents 429 RESOURCE_EXHAUSTED errors by:
  - Tracking RPM, TPM, and RPD per model
  - Smart caching for repeated queries
  - Exponential backoff on 429 errors
  - Model routing (use flash-lite for lightweight tasks)
  - Request deduplication
"""

import hashlib
import json
import threading
import time
from collections import deque
from pathlib import Path
from typing import Optional, Tuple


def _base_dir() -> Path:
    import sys
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
CACHE_DIR = BASE_DIR / "data" / "api_cache"
STATE_PATH = BASE_DIR / "data" / "rate_limit_state.json"

# ── Free tier limits (December 2026) ──────────────────────────────────
# Update these if Google changes limits or you upgrade tier
MODEL_LIMITS = {
    "gemini-3.8-flash":       {"rpm": 5,  "tpm": 250_000, "rpd": 20},
    "gemini-3.5-flash-lite":  {"rpm": 10, "tpm": 250_000, "rpd": 500},
    "gemini-4-hydrogen":      {"rpm": 5,  "tpm": 250_000, "rpd": 20},
    "gemini-4-neon":          {"rpm": 3,  "tpm": 150_000, "rpd": 10},  # paid tier
    "gemini-4-carbon":        {"rpm": 3,  "tpm": 150_000, "rpd": 10},  # paid tier
    "gemini-3.8-live":        {"rpm": 0,  "tpm": 65_000,  "rpd": 0},   # live API
    "default":                {"rpm": 5,  "tpm": 250_000, "rpd": 20},
}

# Cache TTL in seconds
CACHE_TTL = {
    "gemini-3.5-flash-lite": 300,   # 5 min for lite
    "gemini-3.8-flash": 120,        # 2 min for flash
    "default": 60,
}


class RateLimiter:
    """
    Thread-safe rate limiter with caching and backoff.
    Tracks requests per minute, tokens per minute, and requests per day.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._request_times: dict[str, deque] = {}   # model -> deque of timestamps
        self._token_counts: dict[str, deque] = {}    # model -> deque of (timestamp, tokens)
        self._daily_counts: dict[str, int] = {}      # model -> count today
        self._daily_date: str = ""                   # date string for daily reset
        self._backoff_until: dict[str, float] = {}   # model -> timestamp until which we wait
        self._cache: dict[str, tuple] = {}           # hash -> (result, expiry)
        self._consecutive_429: dict[str, int] = {}   # model -> consecutive 429 count

        # Load persisted state
        self._load_state()

        # Start cleanup thread
        self._cleanup_thread = threading.Thread(
            target=self._cleanup_loop, daemon=True, name="RateLimiterCleanup")
        self._cleanup_thread.start()

    def _load_state(self):
        """Load rate limit state from disk."""
        try:
            if STATE_PATH.exists():
                data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                self._daily_counts = data.get("daily_counts", {})
                self._daily_date = data.get("daily_date", "")
                self._backoff_until = data.get("backoff_until", {})
        except Exception:
            pass

    def _save_state(self):
        """Persist rate limit state to disk."""
        try:
            STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            STATE_PATH.write_text(json.dumps({
                "daily_counts": self._daily_counts,
                "daily_date": self._daily_date,
                "backoff_until": self._backoff_until,
            }, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _check_daily_reset(self):
        """Reset daily counters if date changed."""
        today = time.strftime("%Y-%m-%d")
        if self._daily_date != today:
            self._daily_counts.clear()
            self._daily_date = today
            self._save_state()

    def _get_limits(self, model: str) -> dict:
        """Get limits for a model, with fallback to default."""
        return MODEL_LIMITS.get(model, MODEL_LIMITS["default"])

    def can_request(self, model: str, estimated_tokens: int = 0) -> Tuple[bool, float]:
        """
        Check if a request can be made now.
        Returns (allowed, wait_seconds_if_not).
        """
        with self._lock:
            self._check_daily_reset()
            limits = self._get_limits(model)
            now = time.time()

            # Check backoff
            if model in self._backoff_until and now < self._backoff_until[model]:
                wait = self._backoff_until[model] - now
                return False, wait

            # Check RPD (requests per day)
            daily = self._daily_counts.get(model, 0)
            if limits["rpd"] > 0 and daily >= limits["rpd"]:
                # Calculate seconds until midnight Pacific
                return False, self._seconds_until_pacific_midnight()

            # Check RPM (requests per minute)
            if model not in self._request_times:
                self._request_times[model] = deque()
            times = self._request_times[model]

            # Remove entries older than 60 seconds
            cutoff = now - 60
            while times and times[0] < cutoff:
                times.popleft()

            if limits["rpm"] > 0 and len(times) >= limits["rpm"]:
                wait = 60 - (now - times[0])
                return False, max(0.1, wait)

            # Check TPM (tokens per minute)
            if model not in self._token_counts:
                self._token_counts[model] = deque()
            tokens = self._token_counts[model]

            # Remove entries older than 60 seconds
            token_cutoff = now - 60
            total_tokens = 0
            while tokens and tokens[0][0] < token_cutoff:
                tokens.popleft()
            total_tokens = sum(t for _, t in tokens)

            if limits["tpm"] > 0 and total_tokens + estimated_tokens > limits["tpm"]:
                if tokens:
                    wait = 60 - (now - tokens[0][0])
                    return False, max(0.1, wait)
                return False, 1.0

            return True, 0.0

    def record_request(self, model: str, tokens_used: int = 0):
        """Record a successful request."""
        with self._lock:
            now = time.time()

            # Track RPM
            if model not in self._request_times:
                self._request_times[model] = deque()
            self._request_times[model].append(now)

            # Track TPM
            if model not in self._token_counts:
                self._token_counts[model] = deque()
            self._token_counts[model].append((now, tokens_used))

            # Track RPD
            self._check_daily_reset()
            self._daily_counts[model] = self._daily_counts.get(model, 0) + 1

            # Reset consecutive 429 count on success
            self._consecutive_429[model] = 0

            self._save_state()

    def record_429(self, model: str):
        """Record a 429 error and set backoff."""
        with self._lock:
            self._consecutive_429[model] = self._consecutive_429.get(model, 0) + 1
            count = self._consecutive_429[model]

            # Exponential backoff: 5s, 15s, 45s, 135s, 405s (max ~7 min)
            backoff = min(5 * (3 ** (count - 1)), 420)
            self._backoff_until[model] = time.time() + backoff

            print(f"[RateLimiter] ⚠️ 429 on {model} (#{count}) — "
                  f"backing off {backoff}s")
            self._save_state()
            return backoff

    def get_usage_summary(self, model: str) -> dict:
        """Get current usage summary for a model."""
        with self._lock:
            self._check_daily_reset()
            limits = self._get_limits(model)
            now = time.time()

            # Count requests in last 60s
            times = self._request_times.get(model, deque())
            cutoff = now - 60
            rpm_count = sum(1 for t in times if t >= cutoff)

            # Count tokens in last 60s
            tokens = self._token_counts.get(model, deque())
            tpm_count = sum(t for ts, t in tokens if ts >= cutoff)

            daily = self._daily_counts.get(model, 0)

            return {
                "model": model,
                "rpm": f"{rpm_count}/{limits['rpm']}",
                "tpm": f"{tpm_count}/{limits['tpm']}",
                "rpd": f"{daily}/{limits['rpd']}",
                "backoff": max(0, self._backoff_until.get(model, 0) - now),
                "consecutive_429": self._consecutive_429.get(model, 0),
            }

    # ── Caching ───────────────────────────────────────────────────────

    def _cache_key(self, model: str, prompt: str, system: str = "") -> str:
        raw = f"{model}|{system}|{prompt}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def get_cached(self, model: str, prompt: str, system: str = "") -> Optional[str]:
        """Get cached result if available and not expired."""
        key = self._cache_key(model, prompt, system)
        with self._lock:
            if key in self._cache:
                result, expiry = self._cache[key]
                if time.time() < expiry:
                    print(f"[RateLimiter] 💾 Cache hit for {model}")
                    return result
                del self._cache[key]
        return None

    def set_cached(self, model: str, prompt: str, result: str, system: str = ""):
        """Cache a result."""
        key = self._cache_key(model, prompt, system)
        ttl = CACHE_TTL.get(model, CACHE_TTL["default"])
        with self._lock:
            self._cache[key] = (result, time.time() + ttl)

    # ── Cleanup ───────────────────────────────────────────────────────

    def _cleanup_loop(self):
        """Periodically clean up old cache entries."""
        while True:
            time.sleep(60)
            now = time.time()
            with self._lock:
                expired = [k for k, (_, exp) in self._cache.items() if now >= exp]
                for k in expired:
                    del self._cache[k]


# ── Singleton ─────────────────────────────────────────────────────────

_limiter: Optional[RateLimiter] = None
_limiter_lock = threading.Lock()


def get_limiter() -> RateLimiter:
    global _limiter
    with _limiter_lock:
        if _limiter is None:
            _limiter = RateLimiter()
        return _limiter


# ── Smart model routing ───────────────────────────────────────────────

def pick_model(task_type: str) -> str:
    """
    Route to the cheapest model that can handle the task.
    DEFAULT: flash-lite (500 RPD) — only escalate to flash when truly needed.
    """
    routing = {
        # ── flash-lite (500 RPD) — the default for EVERYTHING ──
        "error_analysis":    "gemini-3.5-flash-lite",
        "summary":           "gemini-3.5-flash-lite",
        "language_detect":   "gemini-3.5-flash-lite",
        "translation":       "gemini-3.5-flash-lite",
        "classification":    "gemini-3.5-flash-lite",
        "extraction":        "gemini-3.5-flash-lite",
        "formatting":        "gemini-3.5-flash-lite",
        "validation":        "gemini-3.5-flash-lite",
        "planning":          "gemini-3.5-flash-lite",
        "code_generation":   "gemini-3.5-flash-lite",
        "research":          "gemini-3.5-flash-lite",
        "reasoning":         "gemini-3.5-flash-lite",
        "vision":            "gemini-3.5-flash-lite",
        "conversational":    "gemini-3.5-flash-lite",
        "quick_answer":      "gemini-3.5-flash-lite",
        "tool_call":         "gemini-3.5-flash-lite",
        "context_injection": "gemini-3.5-flash-lite",

        # ── flash (20 RPD) — ONLY for truly complex reasoning ──
        "complex_reasoning": "gemini-3.8-flash",
        "multi_step_plan":   "gemini-3.8-flash",
        "deep_analysis":     "gemini-3.8-flash",
        "architecture":      "gemini-3.8-flash",
        "security_audit":    "gemini-3.8-flash",
    }
    return routing.get(task_type, "gemini-3.5-flash-lite")


def _seconds_until_pacific_midnight() -> float:
    """Calculate seconds until midnight Pacific Time."""
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    pacific = now.astimezone(datetime.timezone(datetime.timedelta(hours=-8)))
    midnight = pacific.replace(hour=0, minute=0, second=0, microsecond=0)
    if midnight <= pacific:
        midnight += datetime.timedelta(days=1)
    return (midnight - pacific).total_seconds()


# ── Wrapper for Gemini calls with rate limiting ──────────────────────

def rate_limited_generate(
    model: str,
    prompt: str,
    system: str = "",
    use_cache: bool = True,
    max_retries: int = 3,
) -> Optional[str]:
    """
    Call Gemini API with rate limiting, caching, and retry logic.
    Returns None if all retries fail.
    """
    limiter = get_limiter()

    # Check cache first
    if use_cache:
        cached = limiter.get_cached(model, prompt, system)
        if cached is not None:
            return cached

    # Estimate tokens (rough: 1 token ≈ 4 chars)
    estimated_tokens = (len(prompt) + len(system)) // 4

    for attempt in range(max_retries + 1):
        # Check rate limits
        allowed, wait = limiter.can_request(model, estimated_tokens)
        if not allowed:
            if wait > 60:
                print(f"[RateLimiter] 🛑 {model} limit reached. "
                      f"Wait {int(wait)}s or use a different model.")
                return None
            print(f"[RateLimiter] ⏳ Waiting {wait:.1f}s for {model}...")
            time.sleep(wait)

        # Make the call
        try:
            from google import genai
            from google.genai import types

            api_key = _get_api_key()
            client = genai.Client(api_key=api_key)

            if system:
                config = types.GenerateContentConfig(system_instruction=system)
                response = client.models.generate_content(
                    model=model, contents=prompt, config=config)
            else:
                response = client.models.generate_content(
                    model=model, contents=prompt)

            result = response.text or ""

            # Record success
            tokens_used = (len(prompt) + len(result)) // 4
            limiter.record_request(model, tokens_used)

            # Cache result
            if use_cache and result:
                limiter.set_cached(model, prompt, result, system)

            return result

        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                backoff = limiter.record_429(model)
                if attempt < max_retries:
                    print(f"[RateLimiter] 🔄 Retry {attempt + 1}/{max_retries} "
                          f"after {backoff}s backoff...")
                    time.sleep(min(backoff, 30))  # Cap individual wait at 30s
                    continue
                else:
                    print(f"[RateLimiter] ❌ Max retries exceeded for {model}")
                    return None
            else:
                # Non-429 error — don't retry rate limit logic
                raise

    return None


def _get_api_key() -> str:
    """Load API key from config."""
    config_path = BASE_DIR / "config" / "api_keys.json"
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        return data.get("gemini_api_key", "")
    except Exception:
        return ""
