# app/notify.py

import os
import httpx
import logging

logger = logging.getLogger(__name__)


async def notify_status(*, contribution_id: str, validation_id: int, status: str):
    url = os.getenv("MARKETPLACE_STATUS_URL")  
    if not url:
        logger.error("MARKETPLACE_STATUS_URL is not set")
        return  # Never crash background tasks

    payload = {
        "validation_id": int(validation_id),
        "contribution_id": contribution_id,
        "status": status,
    }

    logger.info("Sending Marketplace status update | %s", payload)

    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.put(url, json=payload)

        logger.info(
            "Marketplace response | status=%s body=%s",
            response.status_code,
            response.text,
        )

