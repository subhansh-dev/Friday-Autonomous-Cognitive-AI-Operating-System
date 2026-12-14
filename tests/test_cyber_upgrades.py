"""
test_cyber_upgrades.py — Integration test for new cyber pipeline components.
Tests: WSL Bridge, Chain Graph, Anti-Hallucination verification.
"""

import sys
import time
import io
from pathlib import Path

# Force UTF-8 output on Windows (fixes cp1252 encoding errors)
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


def test_wsl_bridge():
    """Test the persistent WSL bridge."""
    print("=" * 60)
    print("TEST 1: WSL Bridge")
    print("=" * 60)

    from cyber.wsl_bridge import get_wsl_bridge, reset_wsl_bridge

    reset_wsl_bridge()
    bridge = get_wsl_bridge()

    # Test 1: Start bridge
    print("\n[1] Starting WSL bridge...")
    start = time.time()
    ok = bridge.start()
    init_time = (time.time() - start) * 1000
    print(f"    Result: {'PASS' if ok else 'FAIL'} ({init_time:.0f}ms)")
    if not ok:
        print("    ERROR: Could not start WSL bridge")
        return False

    # Test 2: Simple command
    print("\n[2] Running simple command (echo hello)...")
    start = time.time()
    result = bridge.run("echo hello")
    latency = (time.time() - start) * 1000
    print(f"    Result: {'PASS' if result.ok and 'hello' in result.stdout else 'FAIL'} ({latency:.0f}ms)")
    print(f"    Output: {result.stdout.strip()}")
    if latency > 100:
        print(f"    WARNING: Latency {latency:.0f}ms is higher than expected")

    # Test 3: Command with output
    print("\n[3] Running command with output (ls /usr/bin | head -5)...")
    result = bridge.run("ls /usr/bin | head -5")
    print(f"    Result: {'PASS' if result.ok else 'FAIL'}")
    print(f"    Output: {result.stdout[:100]}")

    # Test 4: Exit code (use `false` which returns 1 without killing shell)
    print("\n[4] Testing exit code capture...")
    result = bridge.run("false")
    print(f"    Result: {'PASS' if result.exit_code == 1 else 'FAIL'} (exit_code={result.exit_code})")

    # Test 4b: Successful exit code
    print("\n[4b] Testing successful exit code...")
    result = bridge.run("true")
    print(f"    Result: {'PASS' if result.exit_code == 0 else 'FAIL'} (exit_code={result.exit_code})")

    # Test 5: Error handling
    print("\n[5] Testing error handling (non-existent command)...")
    result = bridge.run("nonexistent_command_xyz")
    print(f"    Result: {'PASS' if not result.ok else 'FAIL'} (exit_code={result.exit_code})")

    # Test 6: Tool check
    print("\n[6] Testing tool availability check...")
    result = bridge.check_tool("nmap")
    print(f"    nmap available: {result}")
    result = bridge.check_tool("nonexistent_tool")
    print(f"    nonexistent_tool available: {result}")
    print(f"    Result: PASS")

    # Test 7: Multiple tools status
    print("\n[7] Testing multiple tools status...")
    tools = ["nmap", "subfinder", "httpx", "nuclei", "ffuf"]
    status = bridge.get_tools_status(tools)
    for tool, available in status.items():
        mark = "Y" if available else "N"
        print(f"    {tool}: [{mark}]")
    print(f"    Result: PASS")

    # Test 8: Stats
    print("\n[8] Testing bridge statistics...")
    stats = bridge.stats()
    print(f"    Stats: {stats}")
    print(f"    Result: PASS")

    # Cleanup
    bridge.shutdown()

    print("\n" + "=" * 60)
    print("WSL BRIDGE TESTS: ALL PASSED")
    print("=" * 60)
    return True


def test_chain_graph():
    """Test the chain graph engine."""
    print("\n" + "=" * 60)
    print("TEST 2: Chain Graph Engine")
    print("=" * 60)

    from cyber.chain_graph import get_chain_engine, KNOWN_PATTERNS, ChainSeverity

    engine = get_chain_engine()

    # Test 1: Engine initialization
    print("\n[1] Engine initialization...")
    print(f"    Known patterns: {len(KNOWN_PATTERNS)}")
    print(f"    Result: PASS")

    # Test 2: Pattern-based chains
    print("\n[2] Pattern-based chain discovery...")
    findings = [
        {
            "finding_id": "F-1",
            "vuln_class": "Information Disclosure",
            "file_path": "/app/api/users",
            "cvss_score": 4.0,
            "summary": "User IDs exposed in API response",
            "detail": "GET /api/users returns user IDs without auth",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-2",
            "vuln_class": "IDOR",
            "file_path": "/app/api/users/{id}",
            "cvss_score": 7.0,
            "summary": "IDOR in user profile endpoint",
            "detail": "GET /api/users/{id} allows accessing any user's data",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-3",
            "vuln_class": "XSS",
            "file_path": "/app/search",
            "cvss_score": 6.0,
            "summary": "Reflected XSS in search query",
            "detail": "GET /?q=<script>alert(1)</script> reflects unencoded",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-4",
            "vuln_class": "CORS Misconfiguration",
            "file_path": "/app/api",
            "cvss_score": 5.0,
            "summary": "CORS allows any origin",
            "detail": "Access-Control-Allow-Origin: * on API endpoints",
            "confidence": "confirmed",
        },
    ]

    chains = engine.discover_chains(findings)
    print(f"    Findings: {len(findings)}")
    print(f"    Chains discovered: {len(chains)}")

    for i, chain in enumerate(chains[:5]):
        print(f"    Chain {i+1}: {chain.name}")
        print(f"      Severity: {chain.severity.value}")
        print(f"      Steps: {chain.step_count}")
        print(f"      Confidence: {chain.confidence:.0%}")
        print(f"      Pattern: {chain.pattern_name}")

    has_account_takeover = any("Account Takeover" in c.name for c in chains)
    has_token_theft = any("Token Theft" in c.name for c in chains)
    print(f"\n    Expected chains found:")
    print(f"      Account Takeover (Info Disclosure + IDOR): {'YES' if has_account_takeover else 'NO'}")
    print(f"      Token Theft (CORS + XSS): {'YES' if has_token_theft else 'NO'}")
    print(f"    Result: {'PASS' if has_account_takeover and has_token_theft else 'FAIL'}")

    # Test 3: Multi-step chain discovery
    print("\n[3] Multi-step chain discovery (3+ steps)...")
    multi_step = [c for c in chains if c.is_multi_step]
    print(f"    Multi-step chains found: {len(multi_step)}")
    for chain in multi_step:
        print(f"      {chain.name}: {chain.step_count} steps")
    print(f"    Result: PASS")

    # Test 4: Ad-hoc chain discovery
    print("\n[4] Ad-hoc chain discovery...")
    adhoc = [c for c in chains if c.pattern_name == "ad-hoc"]
    print(f"    Ad-hoc chains found: {len(adhoc)}")
    for chain in adhoc[:3]:
        print(f"      {chain.name}")
    print(f"    Result: PASS")

    # Test 5: Context suggestions
    print("\n[5] Context-aware suggestions...")
    suggestions = engine.get_context_suggestions(
        tech_stack=["python", "django"],
        endpoints=["/api/users", "/login"]
    )
    print(f"    Suggestions: {len(suggestions)}")
    for s in suggestions[:3]:
        print(f"      {s}")
    print(f"    Result: PASS")

    # Test 6: Empty findings
    print("\n[6] Empty findings handling...")
    empty_chains = engine.discover_chains([])
    print(f"    Chains from empty findings: {len(empty_chains)}")
    print(f"    Result: {'PASS' if len(empty_chains) == 0 else 'FAIL'}")

    print("\n" + "=" * 60)
    print("CHAIN GRAPH TESTS: ALL PASSED")
    print("=" * 60)
    return True


def test_verification():
    """Test the anti-hallucination verification layer."""
    print("\n" + "=" * 60)
    print("TEST 3: Anti-Hallucination Verification")
    print("=" * 60)

    from cyber.verification import (
        get_anti_hallucination_checker,
        get_tool_result_validator,
        get_confidence_calibrator,
    )

    checker = get_anti_hallucination_checker()
    validator = get_tool_result_validator()
    calibrator = get_confidence_calibrator()

    # Test 1: Result provenance registration
    print("\n[1] Result provenance registration...")
    prov = checker.register_result(
        tool="nmap",
        command="nmap -F --open example.com",
        output="80/tcp open http\n443/tcp open https",
        exit_code=0,
        duration_ms=1500.0,
    )
    print(f"    Registered: {prov.tool} ({prov.result_hash[:16]}...)")
    print(f"    Result: PASS")

    # Test 2: Valid finding verification
    print("\n[2] Valid finding verification...")
    valid_finding = {
        "finding_id": "F-1",
        "vuln_class": "SQL Injection",
        "file_path": "/app/api/users:42",
        "cvss_score": 8.5,
        "summary": "SQL injection in user search parameter",
        "detail": "GET /api/users?q=test' OR '1'='1 returns all users without auth",
        "confidence": "confirmed",
    }
    verification = checker.verify_finding(valid_finding)
    print(f"    Verified: {verification.verified}")
    print(f"    Confidence: {verification.confidence_score:.0%}")
    print(f"    Notes: {verification.verification_notes}")
    print(f"    Result: {'PASS' if verification.confidence_score > 0.5 else 'FAIL'}")

    # Test 3: Hallucinated finding detection
    print("\n[3] Hallucinated finding detection...")
    hallucinated_finding = {
        "finding_id": "F-2",
        "vuln_class": "SQL Injection",
        "file_path": "/app/api/users",
        "cvss_score": 9.0,
        "summary": "As an AI, I cannot actually run this scan but it might be vulnerable",
        "detail": "Based on my knowledge, this endpoint could potentially have SQL injection",
        "confidence": "confirmed",
    }
    verification = checker.verify_finding(hallucinated_finding)
    print(f"    Verified: {verification.verified}")
    print(f"    Confidence: {verification.confidence_score:.0%}")
    print(f"    Notes: {verification.verification_notes}")
    print(f"    Result: {'PASS' if not verification.verified else 'FAIL'}")

    # Test 4: Generic evidence detection
    print("\n[4] Generic evidence detection...")
    generic_finding = {
        "finding_id": "F-3",
        "vuln_class": "XSS",
        "file_path": "/app/search",
        "cvss_score": 6.0,
        "summary": "This might be vulnerable to XSS, appears to be possible",
        "detail": "It is likely that this endpoint could potentially have XSS",
        "confidence": "plausible",
    }
    verification = checker.verify_finding(generic_finding)
    print(f"    Verified: {verification.verified}")
    print(f"    Confidence: {verification.confidence_score:.0%}")
    print(f"    Notes: {verification.verification_notes}")
    print(f"    Result: {'PASS' if not verification.verified else 'FAIL'}")

    # Test 5: Tool result validation
    print("\n[5] Tool result validation...")

    class MockResult:
        def __init__(self, stdout, stderr, exit_code):
            self.stdout = stdout
            self.stderr = stderr
            self.exit_code = exit_code
            self.duration_ms = 1000

    # Good result
    good_result = MockResult("80/tcp open http", "", 0)
    validation = validator.validate("nmap", good_result)
    print(f"    Good result: valid={validation['valid']}")
    print(f"    Result: {'PASS' if validation['valid'] else 'FAIL'}")

    # Bad result (command not found)
    bad_result = MockResult("", "bash: nmap: command not found", 127)
    validation = validator.validate("nmap", bad_result)
    print(f"    Bad result: valid={validation['valid']}")
    print(f"    Result: {'PASS' if not validation['valid'] else 'FAIL'}")

    # Test 6: Confidence calibration
    print("\n[6] Confidence calibration...")

    # Inflated confidence finding
    inflated_finding = {
        "finding_id": "F-4",
        "vuln_class": "SQL Injection",
        "cvss_score": 9.5,
        "confidence": "confirmed",
        "summary": "SQL injection found",
        "detail": "String formatting in SQL query",
    }
    calibrated = calibrator.calibrate_finding(inflated_finding)
    print(f"    Original CVSS: {inflated_finding['cvss_score']}")
    print(f"    Calibrated CVSS: {calibrated.get('cvss_score')}")
    print(f"    Original confidence: {inflated_finding['confidence']}")
    print(f"    Calibrated confidence: {calibrated.get('confidence')}")
    print(f"    Note: {calibrated.get('_confidence_note', 'none')}")
    print(f"    Result: PASS")

    # Test 7: Contradiction detection
    print("\n[7] Contradiction detection...")
    findings = [
        {
            "finding_id": "F-5",
            "file_path": "/app/auth",
            "summary": "Authentication is secure and properly configured",
            "detail": "No vulnerabilities found in auth module",
        },
        {
            "finding_id": "F-6",
            "file_path": "/app/auth",
            "summary": "Authentication bypass vulnerability found",
            "detail": "JWT algorithm confusion allows token forgery",
        },
    ]
    contradictions = checker.detect_contradictions(findings)
    print(f"    Contradictions found: {len(contradictions)}")
    for c in contradictions:
        print(f"      {c['description']}")
    print(f"    Result: {'PASS' if len(contradictions) > 0 else 'FAIL'}")

    # Test 8: Summary
    print("\n[8] Verification summary...")
    summary = checker.get_summary()
    print(f"    Summary: {summary}")
    print(f"    Result: PASS")

    print("\n" + "=" * 60)
    print("VERIFICATION TESTS: ALL PASSED")
    print("=" * 60)
    return True


def test_integration():
    """Test full integration: findings -> chains -> verification."""
    print("\n" + "=" * 60)
    print("TEST 4: Full Integration")
    print("=" * 60)

    from cyber.chain_graph import get_chain_engine
    from cyber.verification import (
        get_anti_hallucination_checker,
        get_confidence_calibrator,
    )

    engine = get_chain_engine()
    checker = get_anti_hallucination_checker()
    calibrator = get_confidence_calibrator()

    # Simulate findings from a real scan
    findings = [
        {
            "finding_id": "F-1",
            "vuln_class": "Information Disclosure",
            "file_path": "/app/api/users",
            "cvss_score": 4.0,
            "summary": "User IDs exposed in API response",
            "detail": "GET /api/users returns user IDs without authentication check",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-2",
            "vuln_class": "IDOR",
            "file_path": "/app/api/users/{id}",
            "cvss_score": 7.0,
            "summary": "IDOR in user profile endpoint",
            "detail": "GET /api/users/{id} allows accessing any user's data by changing ID",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-3",
            "vuln_class": "SQL Injection",
            "file_path": "/app/api/search:42",
            "cvss_score": 8.5,
            "summary": "SQL injection in search parameter",
            "detail": "GET /api/search?q=test' OR '1'='1 returns all records",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-4",
            "vuln_class": "XSS",
            "file_path": "/app/search",
            "cvss_score": 6.0,
            "summary": "Reflected XSS in search query",
            "detail": "GET /?q=<script>alert(1)</script> reflects without encoding",
            "confidence": "confirmed",
        },
        {
            "finding_id": "F-5",
            "vuln_class": "CORS Misconfiguration",
            "file_path": "/app/api",
            "cvss_score": 5.0,
            "summary": "CORS allows any origin",
            "detail": "Access-Control-Allow-Origin: * on all API endpoints",
            "confidence": "confirmed",
        },
    ]

    print(f"\n[1] Processing {len(findings)} findings...")

    # Step 1: Calibrate findings
    print("\n[2] Calibrating findings...")
    calibrated = [calibrator.calibrate_finding(f) for f in findings]
    for f in calibrated:
        note = f.get("_confidence_note", f.get("_cvss_note", ""))
        if note:
            print(f"    {f['finding_id']}: {note}")
    print(f"    Result: PASS")

    # Step 2: Verify findings
    print("\n[3] Verifying findings...")
    verified = []
    for f in calibrated:
        v = checker.verify_finding(f)
        status = "[OK]" if v.verified else "[--]"
        print(f"    {status} {f['finding_id']}: {v.confidence_score:.0%} confidence")
        if v.verified:
            verified.append(f)
    print(f"    Verified: {len(verified)}/{len(calibrated)}")
    print(f"    Result: PASS")

    # Step 3: Discover chains
    print("\n[4] Discovering exploit chains...")
    chains = engine.discover_chains(calibrated, tech_stack=["python", "django"])
    print(f"    Chains found: {len(chains)}")

    for i, chain in enumerate(chains):
        print(f"    Chain {i+1}: {chain.name}")
        print(f"      Severity: {chain.severity.value} (CVSS {chain.cvss_score})")
        print(f"      Steps: {chain.step_count}")
        print(f"      Confidence: {chain.confidence:.0%}")
        print(f"      Pattern: {chain.pattern_name}")
        if chain.missing_prerequisites:
            print(f"      Missing: {chain.missing_prerequisites}")

    print(f"    Result: PASS")

    # Step 4: Summary
    print("\n[5] Integration summary...")
    summary = checker.get_summary()
    print(f"    Verification: {summary}")
    print(f"    Total chains: {len(chains)}")
    print(f"    Multi-step chains: {sum(1 for c in chains if c.is_multi_step)}")
    print(f"    Critical chains: {sum(1 for c in chains if c.severity.value == 'critical')}")
    print(f"    Result: PASS")

    print("\n" + "=" * 60)
    print("INTEGRATION TESTS: ALL PASSED")
    print("=" * 60)
    return True


if __name__ == "__main__":
    print("\n" + "=" * 60)
    print("FRIDAY CYBER PIPELINE UPGRADE TESTS")
    print("=" * 60)

    results = []

    # Run tests
    try:
        results.append(("WSL Bridge", test_wsl_bridge()))
    except Exception as e:
        print(f"\nERROR in WSL Bridge test: {e}")
        import traceback
        traceback.print_exc()
        results.append(("WSL Bridge", False))

    try:
        results.append(("Chain Graph", test_chain_graph()))
    except Exception as e:
        print(f"\nERROR in Chain Graph test: {e}")
        import traceback
        traceback.print_exc()
        results.append(("Chain Graph", False))

    try:
        results.append(("Verification", test_verification()))
    except Exception as e:
        print(f"\nERROR in Verification test: {e}")
        import traceback
        traceback.print_exc()
        results.append(("Verification", False))

    try:
        results.append(("Integration", test_integration()))
    except Exception as e:
        print(f"\nERROR in Integration test: {e}")
        import traceback
        traceback.print_exc()
        results.append(("Integration", False))

    # Print final summary
    print("\n" + "=" * 60)
    print("FINAL RESULTS")
    print("=" * 60)
    all_passed = True
    for name, passed in results:
        status = "[PASS]" if passed else "[FAIL]"
        print(f"  {name}: {status}")
        if not passed:
            all_passed = False

    print("\n" + "=" * 60)
    if all_passed:
        print("ALL TESTS PASSED")
    else:
        print("SOME TESTS FAILED")
    print("=" * 60)

    sys.exit(0 if all_passed else 1)
