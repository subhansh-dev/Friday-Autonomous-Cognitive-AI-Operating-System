"""
Chain Agent — Builds exploit chains from individual findings.
Updated to use ChainGraphEngine for advanced multi-step chain discovery.
"""
import time
import uuid
from typing import List
from .base_agent import BaseAgent, AgentRole, AgentResult


class ChainAgent(BaseAgent):
    role = AgentRole.CHAIN
    tool_whitelist = ["findings_reader"]
    description = "Discovers and builds exploit chains from individual findings using graph-based analysis."

    def execute(self, context: dict) -> AgentResult:
        start = time.time()
        findings = context.get("findings", [])
        tech_stack = context.get("tech_stack", [])
        endpoints = context.get("endpoints", [])

        if not findings:
            return self._build_result(error="No findings to analyze for chains")

        self.record_decision(
            decision=f"Analyzing {len(findings)} findings for chain potential",
            reasoning="Multi-finding chains can escalate low-severity issues to critical",
            confidence=0.7,
        )

        # Use the new ChainGraphEngine
        try:
            from cyber.chain_graph import get_chain_engine
            engine = get_chain_engine()
            discovered_chains = engine.discover_chains(findings, tech_stack)
        except ImportError:
            # Fallback to basic pattern matching
            discovered_chains = self._fallback_chain_discovery(findings)

        # Get context-aware suggestions
        suggestions = []
        try:
            suggestions = engine.get_context_suggestions(tech_stack, endpoints)
        except Exception:
            pass

        # Convert DiscoveredChain to finding dict format
        chains = []
        for chain in discovered_chains:
            chain_dict = chain.to_dict()
            chain_dict["agent"] = "CHAIN"
            chain_dict["vuln_class"] = "Exploit Chain"
            chain_dict["file_path"] = (
                chain.steps[0].finding_ids[0] if chain.steps else ""
            )
            chains.append(chain_dict)

            self.record_decision(
                decision=f"Built chain: {chain.name} ({chain.step_count} steps)",
                reasoning=f"Severity: {chain.severity.value}, "
                         f"Confidence: {chain.confidence:.0%}, "
                         f"Pattern: {chain.pattern_name}",
                confidence=chain.confidence,
            )

        result = self._build_result(
            findings=chains,
            metadata={
                "chains_found": len(chains),
                "multi_step_chains": sum(1 for c in chains if c.get("is_multi_step")),
                "context_suggestions": suggestions[:5],
                "total_findings_analyzed": len(findings),
            },
        )
        result.duration_ms = (time.time() - start) * 1000
        return result

    def _fallback_chain_discovery(self, findings: list) -> list:
        """Fallback chain discovery if ChainGraphEngine is unavailable."""
        chains = []

        # Index findings by attack vector
        by_vector = {}
        for f in findings:
            vc = f.get("vuln_class", "").lower().strip()
            by_vector.setdefault(vc, []).append(f)

        # Simple complementary pair matching
        COMPLEMENTARY = [
            ("information disclosure", "idor", "Account Takeover", "critical"),
            ("cors misconfiguration", "xss", "Token Theft", "high"),
            ("ssrf", "information disclosure", "Data Exfiltration", "high"),
            ("sql injection", "path traversal", "Full Compromise", "critical"),
            ("command injection", "ssrf", "RCE via Internal Pivot", "critical"),
            ("open redirect", "authentication bypass", "Account Hijack", "critical"),
            ("file upload", "path traversal", "RCE via Webshell", "critical"),
            ("xxe", "ssrf", "XXE to SSRF", "critical"),
            ("ssti", "unsafe deserialization", "SSTI to RCE", "critical"),
            ("csrf", "authentication bypass", "CSRF Account Takeover", "critical"),
        ]

        for vc1, vc2, name, severity in COMPLEMENTARY:
            f1_list = by_vector.get(vc1, [])
            f2_list = by_vector.get(vc2, [])

            if f1_list and f2_list:
                f1 = max(f1_list, key=lambda f: f.get("cvss_score", 0))
                f2 = max(f2_list, key=lambda f: f.get("cvss_score", 0))

                chain_id = f"chain_{uuid.uuid4().hex[:8]}"
                cvss = {"critical": 9.5, "high": 8.0}.get(severity, 7.0)

                chains.append({
                    "id": chain_id,
                    "name": f"Chain: {name}",
                    "description": f"Combining {vc1} and {vc2}",
                    "impact": f"Combined exploit: {vc1} + {vc2}",
                    "severity": severity,
                    "cvss_score": cvss,
                    "steps": [
                        {"step": 1, "vuln_class": vc1,
                         "finding_ids": [f1.get("finding_id", "")],
                         "action": f"Exploit {vc1}",
                         "result": f1.get("summary", "")[:150]},
                        {"step": 2, "vuln_class": vc2,
                         "finding_ids": [f2.get("finding_id", "")],
                         "action": f"Exploit {vc2}",
                         "result": f2.get("summary", "")[:150]},
                    ],
                    "individual_findings": [
                        f1.get("finding_id", ""), f2.get("finding_id", "")
                    ],
                    "confidence": 0.6,
                    "pattern_name": "fallback",
                    "step_count": 2,
                    "is_multi_step": False,
                })

        return chains
