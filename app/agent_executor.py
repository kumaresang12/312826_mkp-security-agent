import json
import uuid
import logging
from pathlib import Path

from a2a.server.agent_execution.agent_executor import AgentExecutor
from a2a.server.agent_execution.context import RequestContext
from a2a.server.events.event_queue import EventQueue
from a2a.server.tasks import TaskUpdater

from a2a.types import (
    TaskState,
    Part,
    DataPart,
)

from a2a.utils import new_task

from app.validation_service import extract_scan_params
from app.main import execute_scan, Task

logger = logging.getLogger(__name__)


class ValidatorAgentExecutor(AgentExecutor):
    """
    Marketplace-Compliant Security Validator Agent Executor
    (Artifact Report Compatible)
    """

    async def execute(self, context: RequestContext, event_queue: EventQueue):

        # -------------------------------------------------
        # Extract scan params + metadata
        # -------------------------------------------------
        scan_params = extract_scan_params({"message": context.message})

        metadata = {
            "contribution_id": scan_params["contribution_id"],
            "validation_id": scan_params["validation_id"],
        }

        # -------------------------------------------------
        # Create Task (submitted)
        # -------------------------------------------------
        task = context.current_task or new_task(context.message)

        if not context.current_task:
            task.history[0].parts[0].root.data["metadata"] = metadata
            await event_queue.enqueue_event(task)

        updater = TaskUpdater(event_queue, task.id, task.context_id)

        # -------------------------------------------------
        # WORKING Update
        # -------------------------------------------------
        await updater.update_status(
            TaskState.working,
            {
                "kind": "message",
                "role": "agent",
                "messageId": str(uuid.uuid4()),
                "parts": [
                    {"kind": "text", "text": "Security validation started..."},
                    {"kind": "data", "data": {"metadata": metadata}},
                ],
            },
        )

        task_obj = Task(task.id)

        try:
            # -------------------------------------------------
            # Execute Scan Workflow
            # -------------------------------------------------
            await execute_scan(task_obj, scan_params)

            # -------------------------------------------------
            # Load Report JSON
            # -------------------------------------------------
            result_path = Path("/app/results") / f"{metadata['contribution_id']}.json"

            if not result_path.exists():
                raise RuntimeError("Validation report was not generated")

            report = json.loads(result_path.read_text())

            # -------------------------------------------------
            # ✅ SEND REPORT AS ARTIFACT STREAM (Marketplace expects this)
            # -------------------------------------------------
            await updater.add_artifact(
                name="security_scan_report",
                parts=[
                    Part(
                        root=DataPart(
                            data={
                                "metadata": metadata,
                                "result": report,
                            }
                        )
                    )
                ],
            )

            # -------------------------------------------------
            # Decide Final State
            # -------------------------------------------------
            if report.get("status") == "failed":
                final_state = TaskState.failed
                final_text = "Validation failed ❌ (see report artifact)"
            else:
                final_state = TaskState.completed
                final_text = "Validation completed successfully ✅"

            # -------------------------------------------------
            # FINAL Terminal Update (after artifact!)
            # -------------------------------------------------
            await updater.update_status(
                final_state,
                {
                    "kind": "message",
                    "role": "agent",
                    "messageId": str(uuid.uuid4()),
                    "parts": [
                        {"kind": "text", "text": final_text},
                        {"kind": "data", "data": {"metadata": metadata}},
                    ],
                },
                final=True,
            )

            return

        except Exception as e:
            logger.exception("Validation execution failed")

            await updater.update_status(
                TaskState.failed,
                {
                    "kind": "message",
                    "role": "agent",
                    "messageId": str(uuid.uuid4()),
                    "parts": [
                        {"kind": "text", "text": f"Validation failed: {str(e)}"},
                        {"kind": "data", "data": {"metadata": metadata}},
                    ],
                },
                final=True,
            )

            return

    # -------------------------------------------------
    # Required cancel()
    # -------------------------------------------------
    async def cancel(self, context: RequestContext, event_queue: EventQueue):
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)

        await updater.update_status(
            TaskState.failed,
            {
                "kind": "message",
                "role": "agent",
                "messageId": str(uuid.uuid4()),
                "parts": [
                    {"kind": "text", "text": "Cancellation not supported"},
                    {"kind": "data", "data": {"metadata": {}}},
                ],
            },
            final=True,
        )

