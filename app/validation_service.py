import asyncio
import uuid
import logging
from threading import Lock
from typing import Dict, Any

from app.notify import notify_status

# ✅ FIX: Import execute_scan correctly from main.py
from app.main import execute_scan, Task

logger = logging.getLogger(__name__)

# -------------------------------------------------
# Task tracking
# -------------------------------------------------
tasks = {}
tasks_lock = Lock()
SCAN_SEMAPHORE = asyncio.Semaphore(4)


# -------------------------------------------------
# A2A payload extractor (STREAMING-COMPATIBLE)
# -------------------------------------------------
def extract_scan_params(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract scan parameters from A2A streaming JSON-RPC request.

    REQUIRED INPUT:
    {
      "repo_url": "...",
      "branch": "...",
      "scm_type": "...",
      "contribution_agent": "...",
      "token": "...",
      "metadata": {
        "contribution_id": "...",
        "validation_id": ...
      }
    }
    """

    try:
        message = params.get("message")
        if not message:
            raise ValueError("Missing message")

        # JSON-RPC dict-based
        if isinstance(message, dict):
            parts = message.get("parts", [])
            if not parts:
                raise ValueError("Missing message parts")
            data = parts[0].get("data")

        # SDK message object
        else:
            parts = getattr(message, "parts", [])
            if not parts:
                raise ValueError("Missing message parts")
            data = parts[0].root.data

        if not data:
            raise ValueError("Missing data part")

        metadata = data.get("metadata", {})
        if not metadata:
            raise ValueError("Missing metadata")

        return {
            "repo_clone_url": data["repo_url"],
            "branch": data.get("branch", "master"),
            "scm_type": data.get("scm_type", "gitlab"),
            "scm_token": data["token"],
            "contribution_agent": data["contribution_agent"],
            "contribution_id": metadata["contribution_id"],
            "validation_id": metadata["validation_id"],
        }

    except Exception as e:
        raise ValueError(f"Invalid A2A message format: {e}")


# -------------------------------------------------
# Task model
# -------------------------------------------------
class TaskStatus(str):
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
# Internal execution helper
# -------------------------------------------------
async def _run(task: Task, scan_params: Dict[str, Any]):
    """
    ✅ FIX: execute_scan now properly called
    """
    async with SCAN_SEMAPHORE:
        await execute_scan(task, scan_params)


# -------------------------------------------------
# Background entry (non-streaming fallback)
# -------------------------------------------------
async def handle_a2a_message(params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        scan_params = extract_scan_params(params)

    except Exception:
        logger.exception("Invalid A2A message format")

        await notify_status(
            contribution_id=params.get("contribution_id", ""),
            validation_id=params.get("validation_id", 0),
            status="failed",
        )
        raise

    task_id = str(uuid.uuid4())
    task = Task(task_id)

    with tasks_lock:
        tasks[task_id] = task

    asyncio.create_task(_run(task, scan_params))

    return {
        "kind": "message",
        "role": "agent",
        "messageId": task_id,
        "parts": [
            {
                "kind": "data",
                "data": {
                    "status": "success",
                    "status_message": "Validation started in background",
                    "contribution_id": scan_params["contribution_id"],
                },
            }
        ],
    }

