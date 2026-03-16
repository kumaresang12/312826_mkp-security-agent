import os
import uvicorn
import logging
from fastapi import FastAPI
from dotenv import load_dotenv

from a2a.types import (
    AgentCard,
    AgentSkill,
    AgentCapabilities,
    SecurityScheme,
    HTTPAuthSecurityScheme,
)
from a2a.server.request_handlers.default_request_handler import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.server.events import InMemoryQueueManager
from a2a.server.apps.jsonrpc.fastapi_app import A2AFastAPIApplication

from app.agent_executor import ValidatorAgentExecutor
from auth.middleware import jwt_introspection_middleware

# -------------------------------------------------
# Environment
# -------------------------------------------------
if os.path.exists(".env"):
    load_dotenv()

# -------------------------------------------------
# Logging
# -------------------------------------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("security-agent")

# -------------------------------------------------
# Config
# -------------------------------------------------
HOST = "0.0.0.0"
PORT = int(os.getenv("PORT", "8000"))

APP_URL = os.getenv("APP_URL")
if not APP_URL:
    raise RuntimeError("APP_URL must be set")

# Public proxy path (Ingress / Gateway)
PROXY_PATH = "/secagent"
AGENT_BASE_PATH = "/"

# -------------------------------------------------
# Agent Card
# -------------------------------------------------
def get_agent_card() -> AgentCard:
    """
    IMPORTANT FIX:
    Your A2A SDK version does NOT support streaming.
    So streaming MUST be disabled.
    """

    capabilities = AgentCapabilities(
        streaming=True,   # ✅ FIX: Disable streaming
        pushNotifications=False,
    )

    skill = AgentSkill(
        id="security_validation",
        name="Security agent",
        description="Security agent validator",
        input_modes=["application/json"],
        output_modes=["application/json"],
        tags=["security", "sast", "a2a"],
    )

    full_url = f"{APP_URL}{PROXY_PATH}{AGENT_BASE_PATH}"

    return AgentCard(
        name="Security agent Validator",
        description="Security agent validator",
        url=full_url,
        version="1.0.0",
        defaultInputModes=["application/json"],
        defaultOutputModes=["application/json"],
        capabilities=capabilities,
        skills=[skill],
        preferred_transport="JSONRPC",

        securitySchemes={
            "BearerAuth": SecurityScheme(
                root=HTTPAuthSecurityScheme(
                    type="http",
                    scheme="bearer",
                    bearerFormat="JWT",
                )
            )
        },
        security=[{"BearerAuth": []}],
    )


# -------------------------------------------------
# Server
# -------------------------------------------------
def build_server() -> FastAPI:
    executor = ValidatorAgentExecutor()

    handler = DefaultRequestHandler(
        agent_executor=executor,
        task_store=InMemoryTaskStore(),
        queue_manager=InMemoryQueueManager(),
    )

    a2a_app = A2AFastAPIApplication(
        agent_card=get_agent_card(),
        http_handler=handler,
    ).build()

    root = FastAPI()

    # Authentication middleware (applies to ALL routes)
    root.middleware("http")(jwt_introspection_middleware)

    # Mount A2A agent UNDER /secagent
    root.mount(PROXY_PATH, a2a_app)

    return root


# -------------------------------------------------
# ASGI app
# -------------------------------------------------
app = build_server()

# -------------------------------------------------
# Entrypoint
# -------------------------------------------------
if __name__ == "__main__":
    uvicorn.run(
        "server:app",
        host=HOST,
        port=PORT,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )

