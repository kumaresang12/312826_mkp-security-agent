import os
import json
import shutil
import subprocess
import logging
import time
from enum import Enum
from typing import Dict, Any
from pathlib import Path
from datetime import datetime, timezone

from fastapi.concurrency import run_in_threadpool

from app.notify import notify_status
from app.mcp_client import load_repo

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("validator")

OPENGREP_BIN = shutil.which("opengrep")
RULES_DIR = os.getenv("OPENGREP_RULES_DIR", "rules")
OPENGREP_TIMEOUT = 600

if not OPENGREP_BIN:
    raise RuntimeError("opengrep not found in PATH")


# -------------------------------------------------
# Models
# -------------------------------------------------
class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Task:
    def __init__(self, task_id: str):
        self.task_id = task_id
        self.status = TaskStatus.PENDING
        self.error: str | None = None


# -------------------------------------------------
# Repo Empty Check Helper
# -------------------------------------------------
def repo_has_scannable_files(repo_dir: Path) -> bool:
    """
    Repo must contain at least one source/config file
    other than README.md.

    If only README exists → repo is considered empty.
    """

    allowed_ext = {
        ".py", ".js", ".ts", ".java",
        ".go", ".rb", ".php",
        ".c", ".cpp", ".cs",
        ".yaml", ".yml", ".json",
        ".tf", ".dockerfile"
    }

    for file in repo_dir.rglob("*"):
        if file.is_file():

            # Ignore README
            if file.name.lower().startswith("readme"):
                continue

            # Ignore .git folder
            if ".git" in file.parts:
                continue

            # Accept valid scannable files
            if file.suffix.lower() in allowed_ext:
                return True

    return False


# -------------------------------------------------
# OpenGrep runner
# -------------------------------------------------
def run_opengrep(scan_dir: str) -> dict:
    cache_dir = os.getenv("OPENGREP_CACHE_DIR", "/tmp/opengrep")
    os.makedirs(cache_dir, exist_ok=True)

    env = os.environ.copy()
    env["HOME"] = cache_dir
    env["OPENGREP_CACHE_DIR"] = cache_dir

    result = subprocess.run(
        [
            OPENGREP_BIN,
            "scan",
            "--json",
            "--config",
            RULES_DIR,
            scan_dir,
        ],
        capture_output=True,
        text=True,
        timeout=OPENGREP_TIMEOUT,
        env=env,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"OpenGrep failed\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )

    return json.loads(result.stdout)


# -------------------------------------------------
# Build raw OpenGrep scan report
# -------------------------------------------------
def build_scan_report(
    *,
    contribution_id: str,
    validation_id: int,
    opengrep_result: dict,
    started_at: float
) -> dict:

    finished_at = time.time()

    severity_map = {
        "CRITICAL": 0,
        "HIGH": 0,
        "MEDIUM": 0,
        "LOW": 0,
    }

    findings = []

    for r in opengrep_result.get("results", []):
        severity = r.get("severity", "LOW").upper()
        severity_map.setdefault(severity, 0)
        severity_map[severity] += 1

        findings.append({
            "id": r.get("check_id", "UNKNOWN"),
            "title": r.get("message", "Security issue detected"),
            "severity": severity,
            "file_path": r.get("path"),
            "line_start": r.get("start", {}).get("line"),
            "line_end": r.get("end", {}).get("line"),
        })

    total = sum(severity_map.values())

    return {
        "metadata": {
            "contribution_id": contribution_id,
            "validation_id": validation_id,
            "agent_name": "Security agent Validator",
            "scan_engine": "OpenGrep",
            "started_at": datetime.fromtimestamp(
                started_at, timezone.utc
            ).isoformat(),
            "completed_at": datetime.fromtimestamp(
                finished_at, timezone.utc
            ).isoformat(),
        },
        "summary": {
            "overall_status": "FAIL" if total > 0 else "PASS",
            "total_findings": total,
            "severity_breakdown": severity_map,
        },
        "findings": findings,
    }


# -------------------------------------------------
# Marketplace Wrapper Report
# -------------------------------------------------
def wrap_marketplace_report(scan_report: dict) -> dict:

    total = scan_report["summary"]["total_findings"]
    breakdown = scan_report["summary"]["severity_breakdown"]
    findings = scan_report.get("findings", [])

    status = "completed" if total == 0 else "failed"

    summary = (
        "Security scan completed successfully. No vulnerabilities found."
        if total == 0
        else f"Security scan failed. {total} vulnerabilities detected."
    )

    checks = []

    # Check 1: Scan executed
    checks.append({
        "name": "OPENGREP_SCAN_EXECUTED",
        "status": "PASS",
        "details": {}
    })

    # Group vulnerabilities
    vulnerabilities = {
        "critical": [],
        "high": [],
        "medium": [],
        "low": []
    }

    for f in findings:
        sev = f.get("severity", "LOW").lower()

        vuln_entry = {
            "id": f.get("id"),
            "title": f.get("title"),
            "file_path": f.get("file_path"),
            "line_start": f.get("line_start"),
            "line_end": f.get("line_end"),
        }

        if sev == "critical":
            vulnerabilities["critical"].append(vuln_entry)
        elif sev == "high":
            vulnerabilities["high"].append(vuln_entry)
        elif sev == "medium":
            vulnerabilities["medium"].append(vuln_entry)
        else:
            vulnerabilities["low"].append(vuln_entry)

    # Check 2: Vulnerabilities found
    if total == 0:
        checks.append({
            "name": "VULNERABILITIES_FOUND",
            "status": "PASS",
            "details": {}
        })
    else:
        checks.append({
            "name": "VULNERABILITIES_FOUND",
            "status": "FAIL",
            "details": {
                "issues": [
                    {
                        "cause": f"{total} vulnerabilities were detected in the repository.",
                        "origin": "OpenGrep scan results",
                        "fix_recommendation": "Fix issues before resubmission."
                    }
                ],
                "vulnerabilities": vulnerabilities
            }
        })

    # Check 3: High/Critical severity present
    high_count = breakdown.get("HIGH", 0) + breakdown.get("CRITICAL", 0)

    if high_count > 0:
        checks.append({
            "name": "HIGH_SEVERITY_PRESENT",
            "status": "FAIL",
            "details": {
                "issues": [
                    {
                        "cause": f"{high_count} HIGH/CRITICAL findings detected.",
                        "origin": "OpenGrep severity classification",
                        "fix_recommendation": "Fix HIGH and CRITICAL issues immediately."
                    }
                ]
            }
        })

    return {
        "name": scan_report["metadata"]["agent_name"],
        "status": status,
        "summary": summary,
        "checks": checks,
    }


# -------------------------------------------------
# Main Scan Workflow
# -------------------------------------------------
async def execute_scan(task: Task, scan_params: Dict[str, Any]):

    task.status = TaskStatus.RUNNING

    contribution_id = scan_params["contribution_id"]
    validation_id = scan_params["validation_id"]

    await notify_status(
        contribution_id=contribution_id,
        validation_id=validation_id,
        status="in_progress",
    )

    repo_dir: Path | None = None
    started_at = time.time()

    try:
        # Clone repo
        repo_dir = await run_in_threadpool(
            load_repo,
            contribution_id=contribution_id,
            validation_id=str(validation_id),
            repo_url=scan_params["repo_clone_url"],
            git_username="token",
            git_pat=scan_params["scm_token"],
            branch=scan_params["branch"],
        )

        # Empty repo check
        if not repo_has_scannable_files(repo_dir):

            empty_repo_report = {
                "name": "Security agent Validator",
                "status": "failed",
                "summary": "Repository is empty. No files available for security validation.",
                "checks": [
                    {
                        "name": "REPO_EMPTY",
                        "status": "FAIL",
                        "details": {
                            "issues": [
                                {
                                    "cause": "Repository contains no scannable files.",
                                    "origin": "Repository contents",
                                    "fix_recommendation": "Add meaningful project files before submitting."
                                }
                            ]
                        }
                    }
                ]
            }

            Path("/app/results").mkdir(parents=True, exist_ok=True)
            Path(f"/app/results/{contribution_id}.json").write_text(
                json.dumps(empty_repo_report, indent=2)
            )

            await notify_status(
                contribution_id=contribution_id,
                validation_id=validation_id,
                status="failed",
            )

            task.status = TaskStatus.FAILED
            return

        # Run OpenGrep
        opengrep_result = await run_in_threadpool(run_opengrep, str(repo_dir))

        # Build scan report
        report = build_scan_report(
            contribution_id=contribution_id,
            validation_id=validation_id,
            opengrep_result=opengrep_result,
            started_at=started_at,
        )

        marketplace_report = wrap_marketplace_report(report)

        # Save report JSON
        Path("/app/results").mkdir(parents=True, exist_ok=True)
        Path(f"/app/results/{contribution_id}.json").write_text(
            json.dumps(marketplace_report, indent=2)
        )

        await notify_status(
            contribution_id=contribution_id,
            validation_id=validation_id,
            status="completed",
        )

        task.status = TaskStatus.COMPLETED

    except Exception as e:
        logger.exception("Security validation failed")

        task.status = TaskStatus.FAILED
        task.error = str(e)

        # ✅ ALWAYS generate failure report
        failure_report = {
            "name": "Security agent Validator",
            "status": "failed",
            "summary": f"Security validation failed. Error: {str(e)}",
            "checks": [
                {
                    "name": "VALIDATION_EXECUTION_FAILED",
                    "status": "FAIL",
                    "details": {
                        "issues": [
                            {
                                "cause": "Validator execution failed before scan completed.",
                                "origin": "Repo clone / MCP tools / OpenGrep runtime",
                                "fix_recommendation": "Ensure repo access + MCP tools availability."
                            }
                        ]
                    }
                }
            ]
        }

        Path("/app/results").mkdir(parents=True, exist_ok=True)
        Path(f"/app/results/{contribution_id}.json").write_text(
            json.dumps(failure_report, indent=2)
        )

        await notify_status(
            contribution_id=contribution_id,
            validation_id=validation_id,
            status="failed",
        )

    finally:
        if repo_dir:
            shutil.rmtree(repo_dir, ignore_errors=True)

