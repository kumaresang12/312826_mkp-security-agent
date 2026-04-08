from typing import Dict, Any, List


def make_check(
    name: str,
    status: str,
    details: Dict[str, Any] | None = None
) -> Dict[str, Any]:
    return {
        "name": name,
        "status": status,   # PASS | FAIL
        "details": details or {}
    }


def build_validator_report(
    agent_name: str,
    scan_result: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Marketplace-required report format:

    {
      "name": "...",
      "status": "completed|failed",
      "summary": "...",
      "checks": [...]
    }
    """

    findings = scan_result.get("results", [])
    total = len(findings)

    high_findings = [
        f for f in findings
        if f.get("extra", {}).get("severity") == "HIGH"
    ]

    checks: List[Dict[str, Any]] = []

    # Scan executed
    checks.append(
        make_check(
            "OPENGREP_SCAN_EXECUTED",
            "PASS",
            {"tool": "opengrep"}
        )
    )

    # Vulnerabilities found
    if total == 0:
        checks.append(
            make_check(
                "VULNERABILITIES_FOUND",
                "PASS",
                {"count": 0}
            )
        )
        status = "completed"
        summary = "Security scan completed successfully. No vulnerabilities detected."
    else:
        checks.append(
            make_check(
                "VULNERABILITIES_FOUND",
                "FAIL",
                {"count": total}
            )
        )
        status = "failed"
        summary = f"Security scan failed. {total} vulnerabilities detected."

    # High severity present
    if high_findings:
        checks.append(
            make_check(
                "HIGH_SEVERITY_PRESENT",
                "FAIL",
                {"high_count": len(high_findings)}
            )
        )
        status = "failed"
    else:
        checks.append(
            make_check(
                "HIGH_SEVERITY_PRESENT",
                "PASS",
                {"high_count": 0}
            )
        )

    return {
        "name": agent_name,
        "status": status,
        "summary": summary,
        "checks": checks,
    }

