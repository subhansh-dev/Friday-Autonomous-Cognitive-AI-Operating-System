# -*- coding: utf-8 -*-
"""
executor.py — FRIDAY Autonomous Task Executor (v2)
Takes a plan from the planner, executes steps with:
  - Persistent task state (survives replans)
  - Result chaining (step N sees step N-1's output)
  - Step verification (checks expected outcomes)
  - Smart replanning (preserves completed progress)
  - Dependency checking (steps run in correct order)
  - Progress persistence (crash recovery)
"""
import json
import re
import sys
import threading
import subprocess
import tempfile
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Dict, Any, List

from agent.planner       import create_plan, replan
from agent.error_handler import analyze_error, generate_fix, ErrorDecision


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
STATE_DIR       = BASE_DIR / "data" / "task_states"

# Shared API key cache to avoid repeated file reads
_api_key_cache: Optional[str] = None


def _get_api_key() -> str:
    global _api_key_cache
    if _api_key_cache:
        return _api_key_cache
    try:
        with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            key = data.get("gemini_api_key", "")
            if not key:
                raise ValueError("gemini_api_key is empty or missing")
            _api_key_cache = key
            return key
    except FileNotFoundError:
        raise FileNotFoundError(f"API config not found at {API_CONFIG_PATH}")
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in api_keys.json: {e}")


def _generate(model_name: str, prompt: str, system: str = "") -> str:
    """Rate-limited Gemini call with caching and retry."""
    from brain.rate_limiter import rate_limited_generate, pick_model

    # Route to appropriate model if the requested one is rate-limited
    result = rate_limited_generate(
        model=model_name, prompt=prompt, system=system, use_cache=True)
    if result is None:
        # Fallback to flash-lite if main model is exhausted
        fallback = pick_model("summary")
        if fallback != model_name:
            print(f"[Executor] 🔄 Falling back to {fallback}")
            result = rate_limited_generate(
                model=fallback, prompt=prompt, system=system, use_cache=True)
    if result is None:
        raise RuntimeError("All models rate-limited. Please wait and retry.")
    return result


# ══════════════════════════════════════════════════════════════════════
# TASK STATE — the heart of multi-step execution
# ══════════════════════════════════════════════════════════════════════

@dataclass
class StepResult:
    """Tracks the result of a single step execution."""
    step_num:    int
    tool:        str
    description: str
    status:      str = "pending"   # pending | running | success | failed | skipped
    output:      str = ""
    error:       str = ""
    attempts:    int = 0
    started_at:  float = 0.0
    finished_at: float = 0.0


@dataclass
class TaskState:
    """
    Persistent state for a multi-step task.
    Survives replans, tracks progress, enables result chaining.
    """
    task_id:        str
    goal:           str
    created_at:     float = field(default_factory=time.time)
    updated_at:     float = field(default_factory=time.time)

    # Plan tracking
    plan:           dict  = field(default_factory=dict)
    current_step:   int   = 0
    total_steps:    int   = 0

    # Step results — keyed by step number
    step_results:   Dict[int, StepResult] = field(default_factory=dict)

    # Execution history (for replanning context)
    completed_steps: List[int] = field(default_factory=list)
    failed_steps:    List[int] = field(default_factory=list)

    # Replan tracking
    replan_count:   int = 0
    max_replans:    int = 3

    # Metrics
    total_tool_calls: int = 0
    start_time:       float = field(default_factory=time.time)

    # Status
    status: str = "created"  # created | running | completed | failed | cancelled

    def mark_step_running(self, step_num: int, tool: str, desc: str):
        """Mark a step as currently running."""
        self.current_step = step_num
        self.step_results[step_num] = StepResult(
            step_num=step_num, tool=tool, description=desc,
            status="running", started_at=time.time(),
        )
        self.updated_at = time.time()

    def mark_step_success(self, step_num: int, output: str):
        """Mark a step as successfully completed."""
        if step_num in self.step_results:
            sr = self.step_results[step_num]
            sr.status = "success"
            sr.output = output[:2000]  # Cap stored output
            sr.finished_at = time.time()
        if step_num not in self.completed_steps:
            self.completed_steps.append(step_num)
        self.total_tool_calls += 1
        self.updated_at = time.time()

    def mark_step_failed(self, step_num: int, error: str):
        """Mark a step as failed."""
        if step_num in self.step_results:
            sr = self.step_results[step_num]
            sr.status = "failed"
            sr.error = error[:500]
            sr.finished_at = time.time()
        if step_num not in self.failed_steps:
            self.failed_steps.append(step_num)
        self.updated_at = time.time()

    def mark_step_skipped(self, step_num: int, reason: str = ""):
        """Mark a step as skipped."""
        if step_num in self.step_results:
            sr = self.step_results[step_num]
            sr.status = "skipped"
            sr.error = reason[:200]
            sr.finished_at = time.time()
        if step_num not in self.completed_steps:
            self.completed_steps.append(step_num)
        self.updated_at = time.time()

    def get_result_summary(self) -> str:
        """Get a summary of all step results for context injection."""
        parts = []
        for num in sorted(self.step_results.keys()):
            sr = self.step_results[num]
            if sr.status == "success" and sr.output:
                parts.append(f"Step {num} ({sr.tool}): {sr.output[:300]}")
        return "\n".join(parts)

    def get_progress_str(self) -> str:
        """Human-readable progress string."""
        done = len(self.completed_steps)
        total = self.total_steps or len(self.plan.get("steps", []))
        return f"Step {self.current_step}/{total} ({done} done, {len(self.failed_steps)} failed)"

    def to_dict(self) -> dict:
        """Serialize for persistence."""
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "current_step": self.current_step,
            "total_steps": self.total_steps,
            "completed_steps": self.completed_steps,
            "failed_steps": self.failed_steps,
            "replan_count": self.replan_count,
            "total_tool_calls": self.total_tool_calls,
            "start_time": self.start_time,
            "status": self.status,
            "step_results": {
                str(k): {
                    "step_num": v.step_num, "tool": v.tool,
                    "description": v.description, "status": v.status,
                    "output": v.output[:500], "error": v.error,
                    "attempts": v.attempts,
                }
                for k, v in self.step_results.items()
            },
        }

    def save(self):
        """Persist state to disk for crash recovery."""
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            path = STATE_DIR / f"{self.task_id}.json"
            path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[Executor] ⚠️ State save failed: {e}")

    @classmethod
    def load(cls, task_id: str) -> Optional["TaskState"]:
        """Load persisted state from disk."""
        try:
            path = STATE_DIR / f"{task_id}.json"
            if not path.exists():
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            state = cls(
                task_id=data["task_id"], goal=data["goal"],
                created_at=data.get("created_at", 0),
                current_step=data.get("current_step", 0),
                total_steps=data.get("total_steps", 0),
                completed_steps=data.get("completed_steps", []),
                failed_steps=data.get("failed_steps", []),
                replan_count=data.get("replan_count", 0),
                total_tool_calls=data.get("total_tool_calls", 0),
                start_time=data.get("start_time", 0),
                status=data.get("status", "created"),
            )
            # Restore step results
            for k, v in data.get("step_results", {}).items():
                sr = StepResult(**v)
                state.step_results[int(k)] = sr
            return state
        except Exception as e:
            print(f"[Executor] ⚠️ State load failed: {e}")
            return None


# ══════════════════════════════════════════════════════════════════════
# RESULT CHAINING — pass context between steps
# ══════════════════════════════════════════════════════════════════════

def _build_step_context(state: TaskState, current_step: dict) -> str:
    """
    Build context from previous step results for the current step.
    This is what enables FRIDAY to chain results across multi-step tasks.
    """
    parts = []

    # Add goal
    parts.append(f"GOAL: {state.goal}")

    # Add previous results
    prev_results = state.get_result_summary()
    if prev_results:
        parts.append(f"\nPREVIOUS STEP RESULTS:\n{prev_results}")

    # Add current step info
    parts.append(f"\nCURRENT STEP {current_step.get('step', '?')}: "
                 f"[{current_step.get('tool', '?')}] "
                 f"{current_step.get('description', '?')}")

    # Add what's been completed
    if state.completed_steps:
        done_tools = [
            state.step_results[n].tool
            for n in state.completed_steps
            if n in state.step_results
        ]
        parts.append(f"COMPLETED TOOLS: {', '.join(done_tools)}")

    return "\n".join(parts)


def _inject_context(
    params: dict,
    tool: str,
    state: TaskState,
    goal: str = "",
) -> dict:
    """
    Inject previous step results into parameters intelligently.
    Now uses TaskState instead of raw dict for richer context.
    """
    if not state.step_results:
        return params

    params = dict(params)

    # For file writes: inject content from previous steps if content is thin
    if tool == "file_controller" and params.get("action") in ("write", "create_file"):
        content = params.get("content", "")
        if not content or len(content) < 50:
            all_outputs = [
                sr.output for sr in state.step_results.values()
                if sr.status == "success" and sr.output
                and len(sr.output) > 100
                and sr.output not in ("Done.", "Completed.")
            ]
            if all_outputs:
                combined = "\n\n---\n\n".join(all_outputs)
                translated = _translate_to_goal_language(combined, goal)
                params["content"] = translated
                print(f"[Executor] 💉 Injected + translated content from "
                      f"{len(all_outputs)} previous steps")

    # For search queries: enrich with context from previous steps
    if tool == "web_search" and not params.get("query"):
        params["query"] = goal

    # For code_helper: pass previous results as context
    if tool in ("code_helper", "dev_agent"):
        prev = state.get_result_summary()
        if prev and not params.get("context"):
            params["context"] = prev[:1000]

    return params


# ── Dangerous code patterns — blocked before execution ────────────────
_DANGEROUS_PATTERNS = [
    "os.system(",
    "subprocess.Popen(",
    "subprocess.call(",
    "subprocess.run(",
    "eval(",
    "exec(",
    "__import__(",
    "compile(",
    "ctypes.",
    "shutil.rmtree(",
    "os.remove(",
    "os.unlink(",
    "importlib.",
    "socket.socket(",
    "urllib.request.urlopen(",
]


def _check_code_safety(code: str) -> Optional[str]:
    """Return reason if code is dangerous, None if safe."""
    for pattern in _DANGEROUS_PATTERNS:
        if pattern in code:
            return f"Contains blocked pattern: {pattern}"
    return None


def _run_generated_code(
    description: str,
    speak: Optional[Callable] = None,
    timeout: int = 120,
) -> str:
    if speak:
        speak("Writing custom code for this task, sir.")

    home      = Path.home()
    desktop   = home / "Desktop"
    downloads = home / "Downloads"
    documents = home / "Documents"

    # Resolve Windows desktop via registry if default path missing
    if not desktop.exists():
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders")
            desktop = Path(winreg.QueryValueEx(key, "Desktop")[0])
        except Exception:
            pass

    system_prompt = (
        "You are an expert Python developer working for FRIDAY AI assistant. "
        "Write clean, complete, working Python code. "
        "Use standard library + common packages. "
        "Install missing packages with subprocess + pip if needed. "
        "NEVER use: os.system, eval, exec, __import__, ctypes, socket. "
        "Return ONLY the Python code. No explanation, no markdown, no backticks.\n\n"
        f"SYSTEM PATHS:\n"
        f"  Desktop   = r'{desktop}'\n"
        f"  Downloads = r'{downloads}'\n"
        f"  Documents = r'{documents}'\n"
        f"  Home      = r'{home}'\n"
    )

    tmp_path = None
    try:
        code = _generate(
            "gemini-3.5-flash-lite",
            f"Write Python code to accomplish this task:\n\n{description}",
            system=system_prompt,
        )
        code = code.strip()
        code = re.sub(r"```(?:python)?\s*", "", code).strip().rstrip("`").strip()

        # Safety check before execution
        danger = _check_code_safety(code)
        if danger:
            print(f"[Executor] 🚫 Generated code blocked: {danger}")
            if speak:
                speak("Generated code was unsafe. Trying a safer approach, sir.")
            raise RuntimeError(f"Code safety check failed: {danger}")

        # Length limit
        if len(code) > 10000:
            code = code[:10000] + "\n# Truncated"

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8"
        ) as f:
            f.write(code)
            tmp_path = f.name

        print(f"[Executor] 🐍 Running generated code: {tmp_path}")
        print(f"[Executor] 📝 Code preview:\n{code[:300]}...")

        result = subprocess.run(
            [sys.executable, tmp_path],
            capture_output=True, text=True,
            timeout=timeout,
            cwd=str(home),
        )

        output = result.stdout.strip()
        error  = result.stderr.strip()

        if result.returncode == 0 and output:
            return output
        elif result.returncode == 0:
            return "Task completed successfully."
        elif error:
            raise RuntimeError(f"Code error: {error[:400]}")
        return "Completed."

    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"Generated code timed out after {timeout} seconds.")
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"Generated code failed: {e}")
    finally:
        # Always clean up temp file — even on timeout or crash
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass


def _detect_language(text: str) -> str:
    try:
        result = _generate(
            "gemini-3.5-flash-lite",
            f"What language is this text written in? "
            f"Reply with ONLY the language name in English "
            f"(e.g. Turkish, English, French).\n\n"
            f"Text: {text[:200]}"
        )
        return result.strip()
    except Exception:
        return "English"


def _translate_to_goal_language(content: str, goal: str) -> str:
    if not goal:
        return content
    try:
        target_lang = _detect_language(goal)
        print(f"[Executor] 🌐 Translating to: {target_lang}")

        prompt = (
            f"You are a professional translator. "
            f"Translate the following text into {target_lang}.\n"
            f"IMPORTANT:\n"
            f"- Translate EVERYTHING, leave nothing in English\n"
            f"- Keep all facts, numbers, and data intact\n"
            f"- Keep the structure and formatting\n"
            f"- Output ONLY the translated text, nothing else\n\n"
            f"Text to translate:\n{content[:4000]}"
        )
        translated = _generate("gemini-3.5-flash-lite", prompt)
        print(f"[Executor] ✅ Translation done ({target_lang})")
        return translated.strip()
    except Exception as e:
        print(f"[Executor] ⚠️ Translation failed: {e}")
        return content


# ── Tool dispatch ─────────────────────────────────────────────────────

def _call_tool(
    tool: str,
    parameters: dict,
    speak: Optional[Callable],
) -> str:
    """Dispatch a tool call to the appropriate action module."""

    # Map tool names to (module_path, function_name, needs_speak)
    TOOL_MAP = {
        "open_app":           ("actions.open_app",          "open_app",          False),
        "web_search":         ("actions.web_search",        "web_search",        False),
        "game_updater":       ("actions.game_updater",      "game_updater",      True),
        "browser_control":    ("actions.browser_control",   "browser_control",   False),
        "file_controller":    ("actions.file_controller",   "file_controller",   False),
        "code_helper":        ("actions.code_helper",       "code_helper",       True),
        "dev_agent":          ("actions.dev_agent",         "dev_agent",         True),
        "send_message":       ("actions.send_message",      "send_message",      False),
        "reminder":           ("actions.reminder",          "reminder",          False),
        "youtube_video":      ("actions.youtube_video",     "youtube_video",     False),
        "weather_report":     ("actions.weather_report",    "weather_action",    False),
        "computer_settings":  ("actions.computer_settings", "computer_settings", False),
        "desktop_control":    ("actions.desktop",           "desktop_control",   False),
        "computer_control":   ("actions.computer_control",  "computer_control",  False),
        "flight_finder":      ("actions.flight_finder",     "flight_finder",     True),
        "web_research":       ("actions.web_research",      "web_research",      False),
        "security_tools":     ("actions.security_tools",    "security_tools",    False),
    }

    # Special case: generated_code (runs model-written code)
    if tool in ("generated_code", "code_runner"):
        description = parameters.get("description", "")
        if not description:
            raise ValueError("generated_code requires a 'description' parameter.")
        timeout = parameters.get("timeout", 120)
        return _run_generated_code(description, speak=speak, timeout=timeout)

    # Special case: screen_process (fire-and-forget)
    if tool == "screen_process":
        from actions.screen_processor import screen_process
        screen_process(parameters=parameters, player=None)
        return "Screen captured and analyzed."

    # Lookup in tool map
    if tool in TOOL_MAP:
        module_path, func_name, needs_speak = TOOL_MAP[tool]
        module = __import__(module_path, fromlist=[func_name])
        fn = getattr(module, func_name)

        call_params = {"parameters": parameters, "player": None}
        if needs_speak:
            call_params["speak"] = speak

        result = fn(**call_params)
        return result if result is not None else "Done."

    # Unknown tool — fall back to code generation
    print(f"[Executor] ⚠️ Unknown tool '{tool}' — "
          f"falling back to generated_code")
    return _run_generated_code(
        f"Accomplish this task: {parameters}", speak=speak)


# ══════════════════════════════════════════════════════════════════════
# AGENT EXECUTOR — state-aware multi-step execution
# ══════════════════════════════════════════════════════════════════════

class AgentExecutor:
    """
    Executes a multi-step plan with:
      - Persistent TaskState tracking progress across steps
      - Result chaining (each step sees previous outputs)
      - Step verification (checks if action had expected effect)
      - Smart replanning (preserves completed work, only redoes failed)
      - Dependency-aware ordering
      - Crash recovery via state persistence
    """

    MAX_REPLAN_ATTEMPTS = 3
    MAX_STEP_ATTEMPTS   = 3
    MAX_TOTAL_TIME      = 600  # 10 minute overall cap

    def __init__(self):
        self._metrics: Dict[str, Any] = {
            "steps_completed": 0,
            "steps_failed": 0,
            "steps_skipped": 0,
            "replan_count": 0,
            "total_time": 0.0,
            "tool_calls": 0,
        }

    def execute(
        self,
        goal: str,
        speak: Optional[Callable] = None,
        cancel_flag: Optional[threading.Event] = None,
        on_step_start: Optional[Callable] = None,
        on_step_done: Optional[Callable] = None,
        task_id: Optional[str] = None,
    ) -> str:
        print(f"\n[Executor] 🎯 Goal: {goal}")
        start_time = time.time()

        # Initialize task state
        import uuid
        state = TaskState(
            task_id=task_id or str(uuid.uuid4())[:8],
            goal=goal,
        )

        completed_steps: List[dict] = []
        plan = create_plan(goal)
        state.plan = plan
        state.total_steps = len(plan.get("steps", []))
        state.status = "running"
        state.save()

        while True:
            # Overall timeout check
            elapsed = time.time() - start_time
            if elapsed > self.MAX_TOTAL_TIME:
                msg = (f"Task timed out after "
                       f"{int(elapsed)}s, sir. "
                       f"Completed {len(completed_steps)} steps.")
                if speak:
                    speak(msg)
                self._metrics["total_time"] = elapsed
                state.status = "failed"
                state.save()
                return msg

            steps = plan.get("steps", [])
            if not steps:
                msg = "I couldn't create a valid plan for this task, sir."
                if speak:
                    speak(msg)
                state.status = "failed"
                state.save()
                return msg

            # Sort steps by dependency order if dependencies exist
            steps = self._sort_by_dependencies(steps)

            success      = True
            failed_step  = None
            failed_error = ""

            for step in steps:
                if cancel_flag and cancel_flag.is_set():
                    if speak:
                        speak("Task cancelled, sir.")
                    state.status = "cancelled"
                    state.save()
                    return "Task cancelled."

                step_num = step.get("step", "?")
                tool     = step.get("tool", "generated_code")
                desc     = step.get("description", "")
                params   = step.get("parameters", {})
                critical = step.get("critical", False)

                # Skip already-completed steps (replan recovery)
                if isinstance(step_num, int) and step_num in state.completed_steps:
                    print(f"[Executor] ⏭️ Step {step_num} already done — skipping")
                    continue

                # Build context from previous results (RESULT CHAINING)
                context = _build_step_context(state, step)
                params  = _inject_context(params, tool, state, goal=goal)

                # Inject context into params for tools that benefit from it
                if context and tool in ("web_search", "web_research", "code_helper", "dev_agent"):
                    if not params.get("context"):
                        params["context"] = context[:500]

                print(f"\n[Executor] ▶️ Step {step_num}: [{tool}] {desc}")
                print(f"[Executor] 📊 {state.get_progress_str()}")

                # Mark as running in state
                state.mark_step_running(
                    step_num if isinstance(step_num, int) else 0,
                    tool, desc,
                )
                state.save()

                # Progress callback
                if on_step_start:
                    try:
                        on_step_start(step_num, tool, desc)
                    except Exception:
                        pass

                attempt  = 1
                step_ok  = False

                while attempt <= self.MAX_STEP_ATTEMPTS:
                    if cancel_flag and cancel_flag.is_set():
                        break
                    try:
                        result = _call_tool(tool, params, speak)
                        result_str = str(result)

                        # ── STEP VERIFICATION ──
                        verified = self._verify_step(
                            step, result_str, state, speak)
                        if not verified:
                            raise RuntimeError(
                                f"Step verification failed: "
                                f"tool returned unexpected result")

                        # Mark success in state
                        if isinstance(step_num, int):
                            state.mark_step_success(step_num, result_str)
                        completed_steps.append(step)
                        self._metrics["steps_completed"] += 1
                        self._metrics["tool_calls"] += 1
                        state.save()

                        print(f"[Executor] ✅ Step {step_num} done: "
                              f"{result_str[:100]}")
                        step_ok = True

                        # Progress callback
                        if on_step_done:
                            try:
                                on_step_done(step_num, "success",
                                             result_str[:200])
                            except Exception:
                                pass
                        break

                    except Exception as e:
                        error_msg = str(e)
                        print(f"[Executor] ❌ Step {step_num} attempt "
                              f"{attempt} failed: {error_msg}")

                        # Mark failure in state
                        if isinstance(step_num, int):
                            state.mark_step_failed(step_num, error_msg)
                            state.save()

                        recovery = analyze_error(
                            step, error_msg, attempt=attempt,
                            max_attempts=self.MAX_STEP_ATTEMPTS)
                        decision = recovery["decision"]
                        user_msg = recovery.get("user_message", "")

                        if speak and user_msg:
                            speak(user_msg)

                        if decision == ErrorDecision.RETRY:
                            attempt += 1
                            wait = min(2 * attempt, 10)
                            time.sleep(wait)
                            continue

                        elif decision == ErrorDecision.SKIP:
                            print(f"[Executor] ⏭️ Skipping step {step_num}")
                            if isinstance(step_num, int):
                                state.mark_step_skipped(step_num, error_msg)
                                state.save()
                            completed_steps.append(step)
                            self._metrics["steps_skipped"] += 1
                            step_ok = True

                            if on_step_done:
                                try:
                                    on_step_done(step_num, "skipped", user_msg)
                                except Exception:
                                    pass
                            break

                        elif decision == ErrorDecision.ABORT:
                            msg = (f"Task aborted, sir. "
                                   f"{recovery.get('reason', '')}")
                            if speak:
                                speak(msg)
                            self._metrics["steps_failed"] += 1
                            self._metrics["total_time"] = time.time() - start_time
                            state.status = "failed"
                            state.save()
                            return msg

                        else:  # REPLAN
                            fix_suggestion = recovery.get("fix_suggestion", "")
                            if fix_suggestion and tool != "generated_code":
                                try:
                                    fixed_step = generate_fix(
                                        step, error_msg, fix_suggestion)
                                    if speak:
                                        speak("Trying an alternative approach, sir.")
                                    res = _call_tool(
                                        fixed_step["tool"],
                                        fixed_step["parameters"],
                                        speak,
                                    )
                                    if isinstance(step_num, int):
                                        state.mark_step_success(
                                            step_num, str(res))
                                        state.save()
                                    completed_steps.append(step)
                                    self._metrics["steps_completed"] += 1
                                    step_ok = True

                                    if on_step_done:
                                        try:
                                            on_step_done(step_num, "fixed",
                                                         str(res)[:200])
                                        except Exception:
                                            pass
                                    break
                                except Exception as fix_err:
                                    print(f"[Executor] ⚠️ Fix failed: {fix_err}")

                            failed_step  = step
                            failed_error = error_msg
                            success      = False
                            break

                if not step_ok and not failed_step:
                    failed_step  = step
                    failed_error = "Max retries exceeded"
                    success      = False
                    self._metrics["steps_failed"] += 1

                if not success:
                    break

            if success:
                self._metrics["total_time"] = time.time() - start_time
                state.status = "completed"
                state.save()
                return self._summarize(goal, completed_steps, speak, state)

            # ── SMART REPLAN — preserve completed progress ──
            state.replan_count += 1
            replan_attempts = state.replan_count

            if replan_attempts >= self.MAX_REPLAN_ATTEMPTS:
                msg = (f"Task failed after {replan_attempts} "
                       f"replan attempts, sir.")
                if speak:
                    speak(msg)
                self._metrics["total_time"] = time.time() - start_time
                self._metrics["replan_count"] = replan_attempts
                state.status = "failed"
                state.save()
                return msg

            if speak:
                speak("Adjusting my approach, sir.")

            print(f"[Executor] 🔄 Replan #{replan_attempts} "
                  f"(preserving {len(state.completed_steps)} completed steps)")

            # Replan with FULL context of what's been done
            plan = replan(
                goal,
                completed_steps,
                failed_step,
                failed_error,
                state=state,  # Pass state for richer replanning context
            )
            state.plan = plan
            state.total_steps = len(plan.get("steps", []))
            state.save()
            self._metrics["replan_count"] = replan_attempts

    def _sort_by_dependencies(self, steps: list) -> list:
        """
        Sort steps by their depends_on field if present.
        Falls back to original order if no dependencies.
        """
        has_deps = any(s.get("depends_on") for s in steps)
        if not has_deps:
            return steps

        sorted_steps = []
        remaining = list(steps)
        resolved = set()

        while remaining:
            progressed = False
            for step in list(remaining):
                deps = step.get("depends_on", [])
                if all(d in resolved for d in deps):
                    sorted_steps.append(step)
                    resolved.add(step.get("step", len(sorted_steps)))
                    remaining.remove(step)
                    progressed = True
            if not progressed:
                # Circular dependency or missing — just append rest
                sorted_steps.extend(remaining)
                break

        return sorted_steps

    def _verify_step(
        self,
        step: dict,
        result: str,
        state: TaskState,
        speak: Optional[Callable],
    ) -> bool:
        """
        Verify that a step's result is plausible.
        Returns True if result looks valid, False if suspicious.
        """
        if not result or result.strip() in ("", "None", "null"):
            print(f"[Executor] ⚠️ Step returned empty result")
            return False

        # Check for common failure indicators
        failure_indicators = [
            "failed", "error", "exception", "traceback",
            "not found", "permission denied", "access denied",
            "timeout", "timed out", "refused", "denied",
        ]
        result_lower = result.lower()
        failure_hits = sum(1 for fi in failure_indicators if fi in result_lower)

        # If result is mostly failure indicators, flag it
        if failure_hits >= 3:
            print(f"[Executor] ⚠️ Step result looks like failure "
                  f"({failure_hits} failure indicators)")
            return False

        # For web_search: check we got actual results
        if step.get("tool") == "web_search":
            if len(result) < 50:
                print(f"[Executor] ⚠️ web_search returned very short result")
                return False

        # For file_controller write: check it says success
        if step.get("tool") == "file_controller":
            if step.get("parameters", {}).get("action") in ("write", "create_file"):
                if "error" in result_lower and "success" not in result_lower:
                    print(f"[Executor] ⚠️ file_controller write may have failed")
                    return False

        return True

    def _summarize(
        self,
        goal: str,
        completed_steps: list,
        speak: Optional[Callable],
        state: Optional[TaskState] = None,
    ) -> str:
        step_count = len(completed_steps)
        fallback = (f"All done, sir. Completed {step_count} "
                    f"step{'s' if step_count != 1 else ''} for: {goal[:60]}.")

        steps_str = "\n".join(
            f"- {s.get('description', '')}" for s in completed_steps)

        # Include actual results in summary prompt for better output
        results_context = ""
        if state:
            results_context = f"\n\nActual results:\n{state.get_result_summary()[:1000]}"

        prompt = (
            f'User goal: "{goal}"\n'
            f"Completed steps:\n{steps_str}"
            f"{results_context}\n\n"
            "Write a single natural sentence summarizing what was "
            "accomplished. Address the user as 'sir'. "
            "Be direct and positive. Max 30 words."
        )
        try:
            summary = _generate("gemini-3.5-flash-lite", prompt)
            summary = summary.strip()
            if not summary or len(summary) > 200:
                summary = fallback
            if speak:
                speak(summary)
            return summary
        except Exception:
            if speak:
                speak(fallback)
            return fallback

    def get_metrics(self) -> Dict[str, Any]:
        """Return execution metrics for logging/monitoring."""
        return dict(self._metrics)
