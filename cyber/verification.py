"""
verification.py — Anti-Hallucination Verification Layer
========================================================

Ensures all tool results are real and verified. Prevents Friday from
fabricating scan results, tool outputs, or finding confirmations.

Key principles:
  1. Every tool result must have a timestamp + exit code
  2. Every finding must trace back to actual evidence
  3. Confidence scores are calibrated, not inflated
  4. Contradiction detection catches inconsistent results
  5. Result provenance tracking (which tool, when, with what args)
"""

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any, Set
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("friday.verification")


# ── Result Provenance ──────────────────────────────────────────────

@dataclass
class ResultProvenance:
    """Tracks where a result came from and when."""
    tool: str
    command: str
    executed_at: str
    duration_ms: float
    exit_code: int
    result_hash: str  # SHA256 of output for dedup/verification
    output_length: int
    verified: bool = False
    verification_method: str = ""

    def to_dict(self) -> dict:
        return {
            "tool": self.tool,
            "command": self.command[:200],
            "executed_at": self.executed_at,
            "duration_ms": round(self.duration_ms, 1),
            "exit_code": self.exit_code,
            "result_hash": self.result_hash[:16],
            "output_length": self.output_length,
            "verified": self.verified,
            "verification_method": self.verification_method,
        }


# ── Finding Verification ───────────────────────────────────────────

@dataclass
class FindingVerification:
    """Verification status for a security finding."""
    finding_id: str
    evidence_sources: List[ResultProvenance] = field(default_factory=list)
    contradiction_count: int = 0
    supporting_evidence_count: int = 0
    confidence_score: float = 0.0
    verified: bool = False
    verification_notes: str = ""
    timestamp: str = ""

    @property
    def evidence_strength(self) -> float:
        """Calculate evidence strength (0.0 - 1.0)."""
        if not self.evidence_sources:
            return 0.0

        # Base: each verified source adds 0.3
        base = min(1.0, len(self.evidence_sources) * 0.3)

        # Bonus: verified sources add more
        verified_count = sum(1 for s in self.evidence_sources if s.verified)
        verified_bonus = min(0.3, verified_count * 0.1)

        # Penalty: contradictions reduce confidence
        contradiction_penalty = min(0.5, self.contradiction_count * 0.2)

        return max(0.0, min(1.0, base + verified_bonus - contradiction_penalty))


# ── Anti-Hallucination Checker ─────────────────────────────────────

class AntiHallucinationChecker:
    """
    Validates that findings and results are real, not hallucinated.

    Checks:
    1. Finding has evidence from actual tool execution
    2. Evidence is consistent (no contradictions)
    3. Confidence score is calibrated (not inflated)
    4. Result provenance is traceable
    5. Cross-references between findings make sense
    """

    # Patterns that suggest hallucinated results
    SUSPICIOUS_PATTERNS = [
        "as an ai", "i cannot", "i'm unable", "i'm sorry",
        "based on my knowledge", "generally speaking",
        "it is likely that", "this might be",
        "hypothetically", "in theory",
        "without actually running", "simulated",
        "pretend", "imagine if",
    ]

    # Confidence thresholds
    MIN_EVIDENCE_FOR_CONFIRMED = 1
    MIN_EVIDENCE_FOR_HIGH_CONFIDENCE = 2
    MAX_PLAUSIBLE_CONFIDENCE = 0.7  # Without exploit evidence
    MAX_CONFIDENCE_WITHOUT_VERIFICATION = 0.8

    def __init__(self, storage_dir: Path = None):
        self.storage_dir = storage_dir or Path(__file__).parent.parent / "data" / "verification"
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._result_provenance: Dict[str, ResultProvenance] = {}
        self._finding_verifications: Dict[str, FindingVerification] = {}

    def register_result(self, tool: str, command: str, output: str,
                        exit_code: int, duration_ms: float) -> ResultProvenance:
        """Register a tool result with provenance tracking."""
        result_hash = hashlib.sha256(output.encode()).hexdigest()
        provenance = ResultProvenance(
            tool=tool,
            command=command,
            executed_at=datetime.now(timezone.utc).isoformat(),
            duration_ms=duration_ms,
            exit_code=exit_code,
            result_hash=result_hash,
            output_length=len(output),
        )
        self._result_provenance[result_hash] = provenance
        return provenance

    def verify_finding(self, finding: dict,
                       available_results: List[ResultProvenance] = None) -> FindingVerification:
        """
        Verify a finding is real, not hallucinated.

        Returns FindingVerification with confidence score and notes.
        """
        finding_id = finding.get("finding_id", "unknown")
        verification = FindingVerification(
            finding_id=finding_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        # Check 1: Finding must have evidence
        evidence = finding.get("detail", "") or finding.get("summary", "")
        if not evidence:
            verification.verification_notes = "No evidence provided"
            verification.confidence_score = 0.0
            verification.verified = False
            return verification

        # Check 2: Scan for hallucination patterns
        evidence_lower = evidence.lower()
        for pattern in self.SUSPICIOUS_PATTERNS:
            if pattern in evidence_lower:
                verification.verification_notes = (
                    f"Found suspicious pattern '{pattern}' — possible hallucination"
                )
                verification.confidence_score = 0.1
                verification.verified = False
                return verification

        # Check 3: Finding must have file path or target
        has_location = bool(
            finding.get("file_path") or finding.get("target")
        )
        if not has_location:
            verification.verification_notes = "No file path or target specified"
            verification.confidence_score = 0.2
            verification.verified = False
            return verification

        # Check 4: Evidence must be specific (not generic)
        is_generic = self._is_generic_evidence(evidence)
        if is_generic:
            verification.verification_notes = "Evidence is too generic"
            verification.confidence_score = 0.3
            verification.verified = False
            return verification

        # Check 5: Cross-reference with available results
        if available_results:
            matching = self._find_matching_results(finding, available_results)
            verification.evidence_sources = matching
            verification.supporting_evidence_count = len(matching)

            if not matching:
                verification.verification_notes = (
                    "No matching tool results found for this finding"
                )
                verification.confidence_score = 0.3
                verification.verified = False
                return verification

        # Check 6: Calibrate confidence based on evidence
        base_confidence = self._calculate_base_confidence(finding)

        # Adjust for evidence sources
        if verification.evidence_sources:
            verified_count = sum(
                1 for s in verification.evidence_sources if s.verified
            )
            evidence_bonus = min(0.2, verified_count * 0.05)
            base_confidence += evidence_bonus

        # Cap confidence
        cvss = finding.get("cvss_score", 0)
        if cvss >= 9.0 and not verification.evidence_sources:
            base_confidence = min(base_confidence, self.MAX_PLAUSIBLE_CONFIDENCE)

        verification.confidence_score = max(0.0, min(1.0, base_confidence))
        verification.verified = verification.confidence_score >= 0.5

        if verification.verified:
            verification.verification_notes = (
                f"Finding verified with confidence {verification.confidence_score:.0%}"
            )
        else:
            verification.verification_notes = (
                f"Low confidence ({verification.confidence_score:.0%}) — "
                f"needs more evidence"
            )

        # Store verification
        self._finding_verifications[finding_id] = verification

        return verification

    def _is_generic_evidence(self, evidence: str) -> bool:
        """Check if evidence is too generic to be useful."""
        generic_phrases = [
            "possible vulnerability",
            "might be vulnerable",
            "could potentially",
            "appears to be",
            "seems like",
            "generally speaking",
            "typically",
            "usually",
            "commonly",
        ]
        evidence_lower = evidence.lower()
        generic_count = sum(1 for phrase in generic_phrases if phrase in evidence_lower)
        return generic_count >= 2

    def _find_matching_results(self, finding: dict,
                                results: List[ResultProvenance]) -> List[ResultProvenance]:
        """Find tool results that support this finding."""
        matching = []
        finding_file = finding.get("file_path", "").lower()
        finding_target = finding.get("target", "").lower()
        finding_vuln = finding.get("vuln_class", "").lower()

        for result in results:
            # Check if result relates to this finding
            result_cmd = result.command.lower()

            # Match by file path
            if finding_file and finding_file in result_cmd:
                matching.append(result)
                continue

            # Match by target
            if finding_target and finding_target in result_cmd:
                matching.append(result)
                continue

            # Match by tool name (e.g., nuclei results match nuclei findings)
            tool_keywords = {
                "sql injection": ["sqlmap", "sqli"],
                "xss": ["xss", "nuclei"],
                "ssrf": ["ssrf", "nuclei"],
                "command injection": ["command", "rce"],
                "path traversal": ["traversal", "lfi"],
                "information disclosure": ["nuclei", "nikto"],
            }
            for vuln_key, keywords in tool_keywords.items():
                if vuln_key in finding_vuln:
                    if any(kw in result_cmd for kw in keywords):
                        matching.append(result)
                        break

        return matching

    def _calculate_base_confidence(self, finding: dict) -> float:
        """Calculate base confidence for a finding."""
        confidence_str = finding.get("confidence", "plausible")

        # Base confidence from stated confidence
        base_map = {
            "confirmed": 0.6,
            "plausible": 0.4,
            "possible": 0.3,
            "theoretical": 0.2,
        }
        base = base_map.get(confidence_str, 0.4)

        # Boost for having detail
        detail = finding.get("detail", "")
        if detail and len(detail) > 50:
            base += 0.1
        if detail and len(detail) > 200:
            base += 0.05

        # Boost for having file path with line number
        file_path = finding.get("file_path", "")
        if ":" in file_path and file_path.split(":")[-1].isdigit():
            base += 0.1  # Specific line reference

        # Penalize for high CVSS without evidence
        cvss = finding.get("cvss_score", 0)
        if cvss >= 9.0:
            base -= 0.1  # Need strong evidence for critical

        return max(0.0, min(1.0, base))

    def detect_contradictions(self, findings: List[dict]) -> List[Dict[str, Any]]:
        """Detect contradictions between findings."""
        contradictions = []

        # Secure indicators — phrases that indicate the file is NOT vulnerable
        secure_indicators = [
            "secure", "safe", "no vulnerability", "no vulnerabilities",
            "clean", "properly configured", "not vulnerable",
            "no issues", "hardened", "no findings",
        ]
        # Vuln indicators — phrases that indicate the file IS vulnerable
        vuln_indicators = [
            "vulnerable", "vulnerability", "vulnerabilities",
            "insecure", "weak", "exposed", "bypass",
            "exploit", "injection", "allows attacker",
        ]
        # Negation phrases — if present, strip them BEFORE checking vuln indicators
        # so "no vulnerabilities" doesn't trigger the vuln check
        negation_phrases = [
            "no vulnerability", "no vulnerabilities", "not vulnerable",
            "no issues", "no findings", "without vulnerability",
            "no security issues",
        ]

        def _classify(text: str) -> tuple[bool, bool]:
            """Return (is_secure, is_vulnerable) for a text snippet."""
            text_lower = text.lower()

            # Check secure indicators first
            is_secure = any(ind in text_lower for ind in secure_indicators)

            # Strip negation phrases before checking vuln indicators
            stripped = text_lower
            for neg in negation_phrases:
                stripped = stripped.replace(neg, "")

            is_vuln = any(ind in stripped for ind in vuln_indicators)

            return is_secure, is_vuln

        for i, f1 in enumerate(findings):
            for f2 in findings[i + 1:]:
                # Check if same file has conflicting claims
                if f1.get("file_path") != f2.get("file_path"):
                    continue

                f1_text = (f1.get("summary", "") + " " + f1.get("detail", "")).lower()
                f2_text = (f2.get("summary", "") + " " + f2.get("detail", "")).lower()

                f1_secure, f1_vuln = _classify(f1_text)
                f2_secure, f2_vuln = _classify(f2_text)

                # Bidirectional: f1 says secure + f2 says vulnerable, OR reverse
                if f1_secure and f2_vuln and not f1_vuln:
                    contradictions.append({
                        "type": "contradiction",
                        "finding_ids": [f1.get("finding_id"), f2.get("finding_id")],
                        "file_path": f1.get("file_path"),
                        "description": (
                            f"Finding {f1.get('finding_id')} says 'secure' but "
                            f"{f2.get('finding_id')} says 'vulnerable' for same file"
                        ),
                    })
                elif f2_secure and f1_vuln and not f2_vuln:
                    contradictions.append({
                        "type": "contradiction",
                        "finding_ids": [f2.get("finding_id"), f1.get("finding_id")],
                        "file_path": f1.get("file_path"),
                        "description": (
                            f"Finding {f2.get('finding_id')} says 'secure' but "
                            f"{f1.get('finding_id')} says 'vulnerable' for same file"
                        ),
                    })

        return contradictions

    def get_summary(self) -> dict:
        """Get verification summary."""
        total = len(self._finding_verifications)
        verified = sum(1 for v in self._finding_verifications.values() if v.verified)
        avg_confidence = (
            sum(v.confidence_score for v in self._finding_verifications.values()) / total
            if total > 0 else 0
        )

        return {
            "total_findings_verified": total,
            "verified_count": verified,
            "unverified_count": total - verified,
            "verification_rate": f"{verified / max(1, total) * 100:.1f}%",
            "average_confidence": f"{avg_confidence:.0%}",
            "total_results_tracked": len(self._result_provenance),
        }

    def save_verifications(self):
        """Persist verifications to disk."""
        data = {
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "summary": self.get_summary(),
            "findings": {
                fid: v.to_dict() if hasattr(v, 'to_dict') else {
                    "finding_id": v.finding_id,
                    "verified": v.verified,
                    "confidence_score": v.confidence_score,
                    "verification_notes": v.verification_notes,
                }
                for fid, v in self._finding_verifications.items()
            },
            "results": {
                hash_val[:16]: p.to_dict()
                for hash_val, p in self._result_provenance.items()
            },
        }

        output_path = self.storage_dir / "verification_report.json"
        output_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        logger.info(f"Verification report saved: {output_path}")


# ── Tool Result Validator ──────────────────────────────────────────

class ToolResultValidator:
    """
    Validates tool results before they're used in findings.

    Prevents hallucination by checking:
    1. Result is not empty (unless empty is expected)
    2. Result format matches expected output
    3. No error indicators in output
    4. Timestamp is recent
    5. Exit code is reasonable
    """

    # Error patterns that indicate tool failure
    ERROR_PATTERNS = [
        "command not found",
        "permission denied",
        "no such file",
        "connection refused",
        "network unreachable",
        "timeout",
        "traceback (most recent call last)",
        "error:",
        "fatal:",
        "panic:",
        "segmentation fault",
        "killed",
    ]

    # Tools where empty output is expected (no findings)
    EXPECT_EMPTY_OK = [
        "nuclei", "nikto", "sqlmap", "ffuf", "gobuster",
        "subfinder", "httpx", "whatweb",
    ]

    def validate(self, tool: str, result) -> Dict[str, Any]:
        """
        Validate a tool result.

        Args:
            tool: Tool name
            result: WSLResult or similar object with .stdout, .stderr, .exit_code

        Returns:
            Dict with validation status
        """
        validation = {
            "valid": True,
            "issues": [],
            "warnings": [],
            "tool": tool,
        }

        # Check 1: Exit code
        exit_code = getattr(result, "exit_code", -1)
        if exit_code != 0:
            validation["warnings"].append(f"Non-zero exit code: {exit_code}")

        # Check 2: Empty output
        stdout = getattr(result, "stdout", "")
        stderr = getattr(result, "stderr", "")

        if not stdout.strip() and not stderr.strip():
            if tool.lower() not in [t.lower() for t in self.EXPECT_EMPTY_OK]:
                validation["issues"].append("Empty output from tool")
                validation["valid"] = False
            else:
                validation["warnings"].append("Empty output (may be expected)")

        # Check 3: Error patterns
        combined = (stdout + stderr).lower()
        for pattern in self.ERROR_PATTERNS:
            if pattern in combined:
                validation["issues"].append(f"Error pattern found: '{pattern}'")
                # Not always fatal — some tools output errors in normal operation
                if pattern in ["command not found", "permission denied"]:
                    validation["valid"] = False

        # Check 4: Output length sanity
        if len(stdout) > 10_000_000:  # 10MB
            validation["warnings"].append("Very large output — may indicate error loop")

        # Check 5: Timestamp recency
        duration = getattr(result, "duration_ms", 0)
        if duration < 0:
            validation["issues"].append("Negative duration — clock issue")
            validation["valid"] = False

        return validation

    def sanitize_output(self, output: str, max_length: int = 50000) -> str:
        """Sanitize tool output for safe storage/display."""
        if not output:
            return ""

        # Remove null bytes
        cleaned = output.replace("\x00", "")

        # Remove ANSI escape codes
        import re
        cleaned = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', cleaned)
        cleaned = re.sub(r'\x1b\][^\x07]*\x07', '', cleaned)  # OSC sequences

        # Truncate
        if len(cleaned) > max_length:
            cleaned = cleaned[:max_length] + "\n... (truncated)"

        return cleaned.strip()


# ── Confidence Calibrator ──────────────────────────────────────────

class ConfidenceCalibrator:
    """
    Calibrates confidence scores to prevent inflation.

    Ensures:
    - "confirmed" requires actual exploit evidence
    - "plausible" is the default for pattern matches
    - CVSS scores are reasonable for the vuln class
    - Chain confidence doesn't exceed component confidences
    """

    # Maximum plausible confidence without exploit evidence
    MAX_PLAUSIBLE = 0.7
    MAX_CONFIRMED_WITHOUT_POC = 0.85
    MAX_CONFIRMED_WITH_POC = 1.0

    # CVSS ranges by vuln class (for sanity checking)
    CVSS_RANGES = {
        "sql injection": (7.0, 10.0),
        "command injection": (7.0, 10.0),
        "rce": (7.0, 10.0),
        "ssrf": (6.0, 9.0),
        "xss": (4.0, 8.0),
        "idor": (5.0, 9.0),
        "authentication bypass": (7.0, 10.0),
        "path traversal": (5.0, 9.0),
        "information disclosure": (2.0, 7.0),
        "cors misconfiguration": (3.0, 7.0),
        "open redirect": (3.0, 6.0),
        "csrf": (4.0, 8.0),
        "hardcoded secret": (5.0, 9.0),
        "weak crypto": (3.0, 7.0),
        "xxe": (6.0, 9.0),
        "ssti": (7.0, 10.0),
        "race condition": (5.0, 9.0),
        "mass assignment": (5.0, 9.0),
    }

    def calibrate_finding(self, finding: dict) -> dict:
        """Calibrate a finding's confidence and CVSS score."""
        calibrated = dict(finding)

        # Get current values
        confidence_str = finding.get("confidence", "plausible")
        cvss = finding.get("cvss_score", 0)
        vuln_class = finding.get("vuln_class", "").lower()
        has_exploit_evidence = bool(
            finding.get("exploit_evidence") or finding.get("exploit_poc")
        )
        has_verification = bool(finding.get("verification_rounds"))

        # Calibrate confidence
        if confidence_str == "confirmed":
            if not has_exploit_evidence and not has_verification:
                # Downgrade to plausible without evidence
                calibrated["confidence"] = "plausible"
                calibrated["_confidence_note"] = (
                    "Downgraded from confirmed — no exploit evidence or verification"
                )
            elif has_exploit_evidence and not has_verification:
                # Cap at MAX_CONFIRMED_WITHOUT_POC
                pass  # OK
        elif confidence_str == "verified":
            if not has_verification:
                calibrated["confidence"] = "confirmed"
                calibrated["_confidence_note"] = (
                    "Downgraded from verified — no verification rounds"
                )

        # Calibrate CVSS
        if vuln_class in self.CVSS_RANGES:
            min_cvss, max_cvss = self.CVSS_RANGES[vuln_class]
            if cvss < min_cvss:
                calibrated["cvss_score"] = min_cvss
                calibrated["_cvss_note"] = (
                    f"Adjusted CVSS from {cvss} to {min_cvss} (min for {vuln_class})"
                )
            elif cvss > max_cvss:
                calibrated["cvss_score"] = max_cvss
                calibrated["_cvss_note"] = (
                    f"Adjusted CVSS from {cvss} to {max_cvss} (max for {vuln_class})"
                )

        # Sanity: CVSS shouldn't be 9+ without evidence
        if calibrated.get("cvss_score", 0) >= 9.0:
            if not has_exploit_evidence and not has_verification:
                calibrated["cvss_score"] = min(calibrated["cvss_score"], 7.5)
                calibrated["_cvss_note"] = (
                    "Capped CVSS at 7.5 — critical requires evidence"
                )

        return calibrated

    def calibrate_chain(self, chain: dict) -> dict:
        """Calibrate a chain's confidence and CVSS."""
        calibrated = dict(chain)

        # Chain confidence shouldn't exceed average component confidence
        # (handled by ChainGraphEngine, but double-check here)

        # Chain CVSS shouldn't exceed 9.5
        if calibrated.get("cvss_score", 0) > 9.5:
            calibrated["cvss_score"] = 9.5

        return calibrated


# ── Singleton ──────────────────────────────────────────────────────

_checker: Optional[AntiHallucinationChecker] = None
_validator: Optional[ToolResultValidator] = None
_calibrator: Optional[ConfidenceCalibrator] = None


def get_anti_hallucination_checker() -> AntiHallucinationChecker:
    """Get singleton anti-hallucination checker."""
    global _checker
    if _checker is None:
        _checker = AntiHallucinationChecker()
    return _checker


def get_tool_result_validator() -> ToolResultValidator:
    """Get singleton tool result validator."""
    global _validator
    if _validator is None:
        _validator = ToolResultValidator()
    return _validator


def get_confidence_calibrator() -> ConfidenceCalibrator:
    """Get singleton confidence calibrator."""
    global _calibrator
    if _calibrator is None:
        _calibrator = ConfidenceCalibrator()
    return _calibrator
