"""
Hunter Agent — Tests one attack surface per spawn. Finds vulnerabilities.
Two modes: code_analysis (regex on source) and dynamic_scan (live target).
Updated to use persistent WSL bridge for minimal latency.
"""
import json
import re
import time
from pathlib import Path
from typing import List
from .base_agent import BaseAgent, AgentRole, AgentResult

# Cross-platform path + WSL tool routing
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from actions.resilience import normalize_path

CODE_EXTENSIONS = {".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs",
                   ".java", ".php", ".rb", ".c", ".cpp", ".h", ".cs"}
SKIP_PATTERNS = [".git", "node_modules", "__pycache__", ".venv", "venv",
                 ".mypy_cache", ".pytest_cache", "dist", "build"]

VULN_PATTERNS = {
    "SQL Injection": [
        (r"execute\s*\(\s*[\"'].*%s", "String formatting in SQL execute"),
        (r"f\".*SELECT.*{", "f-string in SQL query"),
        (r"\.format\(.*SELECT", ".format() in SQL query"),
        (r"execute\(.*\+", "String concatenation in SQL execute"),
    ],
    "Command Injection": [
        (r"subprocess\.(call|run|Popen)\(.*shell\s*=\s*True", "Shell=True in subprocess"),
        (r"os\.system\(", "os.system() call"),
        (r"os\.popen\(", "os.popen() call"),
        (r"eval\(", "eval() call"),
        (r"exec\(", "exec() call"),
    ],
    "Path Traversal": [
        (r"open\(.*\+.*request", "User input in file open"),
        (r"send_file\(.*request", "User input in send_file"),
        (r"os\.path\.join\(.*request", "User input in path join"),
    ],
    "Hardcoded Secret": [
        (r"password\s*=\s*[\"'][^\"']{3,}[\"']", "Hardcoded password"),
        (r"api_key\s*=\s*[\"'][^\"']{10,}[\"']", "Hardcoded API key"),
        (r"secret\s*=\s*[\"'][^\"']{8,}[\"']", "Hardcoded secret"),
        (r"token\s*=\s*[\"'][^\"']{10,}[\"']", "Hardcoded token"),
    ],
    "Unsafe Deserialization": [
        (r"pickle\.loads?\(", "Pickle deserialization"),
        (r"yaml\.load\([^)]*\)", "Unsafe YAML load"),
    ],
    "Weak Crypto": [
        (r"md5\(", "MD5 hash usage"),
        (r"sha1\(", "SHA1 hash usage"),
        (r"DES\.", "DES encryption"),
    ],
    "XSS": [
        (r"innerHTML\s*=", "innerHTML assignment"),
        (r"document\.write\(", "document.write call"),
        (r"\.html\(", "jQuery .html() call"),
        (r"dangerouslySetInnerHTML", "React dangerouslySetInnerHTML"),
    ],
    "SSRF": [
        (r"requests\.(get|post)\(.*request\.", "User-controlled URL in request"),
        (r"urllib\.request\.urlopen\(.*request", "User URL in urlopen"),
    ],
    "Auth Bypass": [
        (r"password.*==.*request", "Password comparison with request data"),
        (r"if.*token.*==.*\"", "Hardcoded token comparison"),
    ],
    "Prompt Injection Risk": [
        (r"system_prompt.*\+.*user", "System prompt concatenated with user input"),
        (r"system_instruction.*request", "System instruction from request"),
    ],
}


def _get_bridge():
    """Get the WSL bridge instance."""
    try:
        from cyber.wsl_bridge import get_wsl_bridge
        return get_wsl_bridge()
    except ImportError:
        return None


class HunterAgent(BaseAgent):
    role = AgentRole.HUNTER
    tool_whitelist = ["regex_scan", "nuclei", "ffuf", "gobuster", "sqlmap", "nikto"]
    description = "Vulnerability hunter: scans code and live targets for security issues."

    def execute(self, context: dict) -> AgentResult:
        start = time.time()
        mode = context.get("mode", "code_analysis")
        target = context.get("target", "")

        if not target:
            return self._build_result(error="No target specified")

        self.record_decision(
            decision=f"Hunting in {mode} mode on {target}",
            reasoning=f"Mode selection: {mode} based on context",
            confidence=0.8,
        )

        if mode == "code_analysis":
            findings = self._code_analysis(target, context)
        elif mode == "dynamic_scan":
            findings = self._dynamic_scan(target, context)
        else:
            findings = self._code_analysis(target, context)

        # Deduplicate by finding_id
        seen = set()
        unique = []
        for f in findings:
            fid = f.get("finding_id", "")
            if fid not in seen:
                seen.add(fid)
                unique.append(f)

        result = self._build_result(findings=unique)
        result.duration_ms = (time.time() - start) * 1000
        return result

    def _code_analysis(self, target: str, context: dict) -> List[dict]:
        """Static analysis: regex patterns on source code."""
        findings = []
        target_path, path_err = normalize_path(target)

        if not target_path.exists():
            self.record_decision(
                decision="Target path does not exist",
                reasoning=path_err or f"Cannot access {target}",
                confidence=0.0,
            )
            return findings

        files_scanned = 0
        for f in target_path.rglob("*"):
            if not f.is_file():
                continue
            if any(skip in str(f) for skip in SKIP_PATTERNS):
                continue
            if f.suffix.lower() not in CODE_EXTENSIONS:
                continue

            try:
                content = f.read_text(encoding="utf-8", errors="ignore")
                lines = content.split("\n")
                files_scanned += 1

                for line_num, line in enumerate(lines, 1):
                    stripped = line.strip()
                    if stripped.startswith("#") or stripped.startswith("//"):
                        continue

                    for vuln_class, patterns in VULN_PATTERNS.items():
                        for pattern, description in patterns:
                            if re.search(pattern, line, re.IGNORECASE):
                                import hashlib
                                raw = f"{f}:{vuln_class}:{line_num}"
                                fid = hashlib.sha256(raw.encode()).hexdigest()[:16]
                                findings.append({
                                    "agent": "HUNTER",
                                    "vuln_class": vuln_class,
                                    "finding_id": fid,
                                    "file_path": str(f.relative_to(target_path)),
                                    "confidence": "plausible",
                                    "cvss_score": 7.5,
                                    "summary": f"{vuln_class} at {f.name}:{line_num} — {description}",
                                    "detail": stripped[:200],
                                    "target": str(f),
                                })
                                break  # One match per pattern per line
            except Exception:
                continue

        self.record_decision(
            decision=f"Scanned {files_scanned} files, found {len(findings)} potential issues",
            reasoning="Regex pattern matching on source code",
            confidence=0.6,
        )
        return findings

    def _dynamic_scan(self, target: str, context: dict) -> List[dict]:
        """Dynamic scanning: run tools against live target via WSL bridge."""
        findings = []
        bridge = _get_bridge()

        if not bridge:
            self.record_decision(
                decision="WSL bridge unavailable — skipping dynamic scan",
                reasoning="Cannot run Kali tools without WSL bridge",
                confidence=0.0,
            )
            return findings

        # Quick nuclei scan on primary target
        nuclei_findings = self._run_nuclei(bridge, target)
        findings.extend(nuclei_findings)

        # FFUF on common paths
        if context.get("run_fuzz"):
            fuzz_findings = self._run_ffuf(bridge, target)
            findings.extend(fuzz_findings)

        return findings

    def _run_nuclei(self, bridge, target: str) -> List[dict]:
        """Run nuclei scanner via WSL bridge."""
        result = bridge.run_tool(
            "nuclei",
            f"-u {target} -severity low,medium,high,critical -silent -json",
            timeout=180,
            parse_json=False,  # nuclei outputs JSONL, not a single JSON
        )

        findings = []
        if result.ok:
            for line in result.stdout.strip().split("\n"):
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    findings.append({
                        "agent": "HUNTER",
                        "vuln_class": data.get("info", {}).get("name", "Unknown"),
                        "finding_id": f"nuclei_{data.get('template-id', 'unknown')}",
                        "file_path": data.get("matched-at", target),
                        "confidence": "confirmed",
                        "cvss_score": float(data.get("info", {}).get("severity", "medium") == "high") * 7 + 5,
                        "summary": f"Nuclei: {data.get('info', {}).get('name', 'Unknown')} at {data.get('matched-at', '')}",
                        "detail": json.dumps(data.get("info", {}))[:500],
                        "target": target,
                    })
                except json.JSONDecodeError:
                    continue
        return findings

    def _run_ffuf(self, bridge, target: str) -> List[dict]:
        """Run ffuf directory fuzzing via WSL bridge."""
        wordlist = "/usr/share/wordlists/dirb/common.txt"
        result = bridge.run_tool(
            "ffuf",
            f"-u {target}/FUZZ -w {wordlist} "
            f"-mc 200,301,302,403 -t 30 -o /dev/stdout -of json",
            timeout=180,
            parse_json=False,
        )

        findings = []
        if result.ok:
            try:
                data = json.loads(result.stdout)
                for r in data.get("results", [])[:20]:
                    findings.append({
                        "agent": "HUNTER",
                        "vuln_class": "Directory Discovery",
                        "finding_id": f"ffuf_{r.get('input', {}).get('FUZZ', '')}",
                        "file_path": r.get("url", target),
                        "confidence": "confirmed",
                        "cvss_score": 2.0,
                        "summary": f"Directory found: {r.get('url', '')} ({r.get('status', '')})",
                        "detail": f"Length: {r.get('length', '')}, Words: {r.get('words', '')}",
                        "target": target,
                    })
            except json.JSONDecodeError:
                pass
        return findings
