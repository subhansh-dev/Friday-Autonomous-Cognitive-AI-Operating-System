"""
Recon Agent — Subdomain enum, live host probing, tech detection, endpoint crawling.
Updated to use persistent WSL bridge for minimal latency.
"""
import json
import re
import time
from pathlib import Path
from typing import List
from .base_agent import BaseAgent, AgentRole, AgentResult


def _get_bridge():
    """Get the WSL bridge instance."""
    try:
        from cyber.wsl_bridge import get_wsl_bridge
        return get_wsl_bridge()
    except ImportError:
        return None


class ReconAgent(BaseAgent):
    role = AgentRole.RECON
    tool_whitelist = ["subfinder", "httpx", "nmap", "whatweb", "gospider", "katana",
                      "dnsx", "naabu", "curl", "header_check", "extract_domains", "extract_urls"]
    description = "Reconnaissance: subdomain enumeration, live host probing, tech detection, port scanning."

    def execute(self, context: dict) -> AgentResult:
        start = time.time()
        target = context.get("target", "")
        if not target:
            return self._build_result(error="No target specified")

        self.record_decision(
            decision=f"Starting recon on {target}",
            reasoning="First phase: map the attack surface",
            confidence=0.9,
        )

        bridge = _get_bridge()
        if not bridge:
            return self._build_result(
                error="WSL bridge unavailable — cannot run Kali tools"
            )

        attack_surface = {
            "subdomains": [],
            "live_hosts": [],
            "open_ports": [],
            "technologies": [],
            "endpoints": [],
            "headers": {},
        }

        # Phase 1: Subdomain enumeration
        domain = self._extract_domain(target)
        if domain:
            subs = self._run_subfinder(bridge, domain)
            attack_surface["subdomains"] = subs
            self.record_decision(
                decision=f"Found {len(subs)} subdomains",
                reasoning="subfinder enumeration via WSL bridge",
                confidence=0.8,
            )

            # Phase 2: Live host probing
            all_hosts = [domain] + subs
            live = self._run_httpx(bridge, all_hosts[:50])
            attack_surface["live_hosts"] = live
            self.record_decision(
                decision=f"Found {len(live)} live hosts",
                reasoning="httpx probe for live hosts",
                confidence=0.85,
            )

        # Phase 3: Port scanning (top ports only for speed)
        ports = self._run_port_scan(bridge, target)
        attack_surface["open_ports"] = ports

        # Phase 4: Technology detection on primary target
        techs = self._run_whatweb(bridge, target)
        attack_surface["technologies"] = techs

        # Phase 5: Header analysis
        headers = self._check_headers(bridge, target)
        attack_surface["headers"] = headers

        # Phase 6: Endpoint discovery
        endpoints = self._crawl_endpoints(bridge, target)
        attack_surface["endpoints"] = endpoints

        # Build findings
        findings = []
        findings.append({
            "agent": "RECON",
            "vuln_class": "Reconnaissance",
            "finding_id": f"recon_{domain or target}",
            "file_path": target,
            "confidence": "confirmed",
            "cvss_score": 0,
            "summary": (f"Recon: {len(attack_surface['subdomains'])} subdomains, "
                       f"{len(attack_surface['live_hosts'])} live, "
                       f"{len(attack_surface['open_ports'])} ports, "
                       f"{len(attack_surface['endpoints'])} endpoints"),
            "detail": json.dumps(attack_surface, default=str)[:2000],
        })

        # Flag interesting findings
        if len(attack_surface["open_ports"]) > 10:
            findings.append({
                "agent": "RECON",
                "vuln_class": "Information Disclosure",
                "finding_id": f"recon_many_ports_{domain}",
                "file_path": target,
                "confidence": "plausible",
                "cvss_score": 3.0,
                "summary": f"{len(attack_surface['open_ports'])} open ports detected — broad attack surface",
                "detail": json.dumps(attack_surface["open_ports"]),
            })

        result = self._build_result(
            findings=findings,
            metadata={"attack_surface": attack_surface},
        )
        result.duration_ms = (time.time() - start) * 1000
        return result

    def _extract_domain(self, target: str) -> str:
        """Extract domain from URL."""
        target = target.replace("https://", "").replace("http://", "")
        return target.split("/")[0].split(":")[0]

    def _run_subfinder(self, bridge, domain: str) -> List[str]:
        """Run subfinder for subdomain enumeration via WSL bridge."""
        result = bridge.run_tool(
            "subfinder",
            f"-d {domain} -silent",
            timeout=60,
        )
        if result.ok:
            return [s.strip() for s in result.stdout.strip().split("\n") if s.strip()]
        return []

    def _run_httpx(self, bridge, hosts: List[str]) -> List[str]:
        """Run httpx to probe for live hosts via WSL bridge."""
        if not hosts:
            return []
        input_data = "\n".join(hosts)
        result = bridge.run(
            f"echo '{input_data}' | httpx -silent -status-code -title",
            timeout=120,
        )
        if result.ok:
            live = []
            for line in result.stdout.strip().split("\n"):
                if line.strip():
                    host = line.split()[0] if line.split() else line
                    live.append(host)
            return live
        return []

    def _run_port_scan(self, bridge, target: str) -> List[int]:
        """Quick port scan with nmap top ports via WSL bridge."""
        domain = self._extract_domain(target)
        result = bridge.run_tool(
            "nmap",
            f"-F --open -oG - {domain}",
            timeout=60,
        )
        ports = []
        if result.ok:
            for match in re.finditer(r"(\d+)/open", result.stdout):
                ports.append(int(match.group(1)))
        return sorted(ports)

    def _run_whatweb(self, bridge, target: str) -> List[str]:
        """Run whatweb for technology detection via WSL bridge."""
        result = bridge.run_tool(
            "whatweb",
            f"--silent {target}",
            timeout=30,
        )
        if result.ok:
            techs = re.findall(r"\[([^\]]+)\]", result.stdout)
            return list(set(techs))
        return []

    def _check_headers(self, bridge, target: str) -> dict:
        """Check HTTP security headers via WSL bridge curl."""
        result = bridge.run(
            f"curl -sI -L --max-time 10 {target}",
            timeout=15,
        )
        headers = {}
        if result.ok:
            security_headers = [
                "server", "x-powered-by", "x-frame-options",
                "content-security-policy", "strict-transport-security",
                "x-content-type-options", "x-xss-protection",
                "access-control-allow-origin", "set-cookie",
            ]
            for line in result.stdout.split("\n"):
                for header in security_headers:
                    if line.lower().startswith(header + ":"):
                        headers[header] = line.split(":", 1)[1].strip()
        return headers

    def _crawl_endpoints(self, bridge, target: str) -> List[str]:
        """Quick endpoint crawl with curl + link extraction via WSL bridge."""
        result = bridge.run(
            f"curl -sL --max-time 10 {target}",
            timeout=15,
        )
        endpoints = set()
        if result.ok:
            for match in re.finditer(r'(?:href|src|action)=["\']([^"\']+)["\']', result.stdout):
                url = match.group(1)
                if url.startswith("/") or url.startswith(target):
                    endpoints.add(url)
        return sorted(endpoints)[:100]
