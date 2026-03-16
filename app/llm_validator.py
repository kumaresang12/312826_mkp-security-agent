import json
import httpx
import re
import os
from dataclasses import dataclass
from typing import Any

from dotenv import load_dotenv
from langchain_openai import AzureChatOpenAI
from langgraph.prebuilt import create_react_agent
from langchain_core.messages import BaseMessage, SystemMessage

from .models import A2AComplianceResult

if os.path.exists(".env"):
    load_dotenv()

# -------------------------------------------------
# LLM Config Model
# -------------------------------------------------

@dataclass
class LLMConfig:
    provider: str
    model: str              # Azure DEPLOYMENT name
    endpoint: str           # Base Azure OpenAI endpoint
    token: str
    api_version: str


# -------------------------------------------------
# Fetch LLM config from Marketplace
# -------------------------------------------------

async def fetch_llm_config() -> LLMConfig:
    url = f"{os.getenv('APP_URL')}/{os.getenv('LLM_CONFIG_API')}"

    headers = {
        "accept": "application/json",
        "Authorization": f"Bearer {os.getenv('MARKETPLACE_TOKEN')}",
    }

    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(url, headers=headers)
        response.raise_for_status()

    payload = response.json()

    if payload.get("status_code") != 200:
        raise RuntimeError("Failed to fetch LLM config")

    data = payload.get("data")
    if not data:
        raise RuntimeError("No LLM config returned")

    llm = data[0]

    if llm.get("provider") != "Azure OpenAI":
        raise ValueError(f"Unsupported provider: {llm.get('provider')}")

    return LLMConfig(
        provider=llm["provider"],
        model=llm["model"],                 # deployment name
        endpoint=llm["endpoint"].rstrip("/"),
        token=llm["token"],
        api_version=os.getenv(
            "AZURE_API_VERSION", "2024-02-15-preview"
        ),
    )


# -------------------------------------------------
# Build Azure OpenAI LLM
# -------------------------------------------------

def build_llm(config: LLMConfig) -> AzureChatOpenAI:
    return AzureChatOpenAI(
        openai_api_key=config.token,
        azure_endpoint=config.endpoint,
        azure_deployment=config.model,
        openai_api_version=config.api_version,
        temperature=0,
    )


# -------------------------------------------------
# Helpers
# -------------------------------------------------

def build_failure_result(reason: str) -> A2AComplianceResult:
    return A2AComplianceResult(
        is_a2a_compliant=False,
        checks=[
            {
                "name": "A2A Validation",
                "status": "FAIL",
                "reason": reason,
            }
        ],
        summary=reason,
    )


def extract_text_from_message(msg: Any) -> tuple[str | None, str | None]:
    if isinstance(msg, BaseMessage):
        role = "assistant" if msg.type == "ai" else "user"
        return role, msg.content

    if isinstance(msg, dict):
        role = msg.get("role")
        content = msg.get("content")

        if content is None and "parts" in msg:
            for p in msg["parts"]:
                if p.get("kind") == "text":
                    content = p.get("text")
                    break

        return role, content

    return None, None


def extract_json_from_llm(content: str) -> dict:
    if not content:
        raise ValueError("Empty LLM response")

    fenced = re.search(
        r"```(?:json)?\s*(\{.*?\})\s*```",
        content,
        re.DOTALL,
    )
    if fenced:
        return json.loads(fenced.group(1))

    raw = re.search(r"(\{.*\})", content, re.DOTALL)
    if raw:
        return json.loads(raw.group(1))

    raise ValueError("No valid JSON found in LLM output")


# -------------------------------------------------
# Agent invocation
# -------------------------------------------------

async def invoke_validator_agent(agent, state: dict, contribution_id: str) -> dict:
    try:
        return await agent.ainvoke(state)
    except Exception as e:
        raise RuntimeError(
            f"[{contribution_id}] Validator agent invocation failed"
        ) from e


def extract_compliance_result(
    agent_result: dict,
    contribution_id: str,
) -> A2AComplianceResult:

    messages = (
        agent_result.get("messages")
        or agent_result.get("output")
        or []
    )

    for msg in reversed(messages):
        role, content = extract_text_from_message(msg)
        if role == "assistant" and content:
            try:
                data = extract_json_from_llm(content)
                return A2AComplianceResult(**data)
            except Exception:
                return build_failure_result(
                    "LLM returned invalid or non-A2A JSON output"
                )

    return build_failure_result("LLM did not return a validation result")


# -------------------------------------------------
# System Prompt
# -------------------------------------------------

A2A_SYSTEM_PROMPT = """
You are in Security agent validator.

Ignore:
- Programming language
- Framework used
- Business logic
- Runtime behavior

Validate ONLY what is explicitly present in repository files.

Return STRICT JSON in this schema:

{
  "is_a2a_compliant": boolean,
  "checks": [
    {
      "name": string,
      "status": "PASS" | "FAIL",
      "reason": string
    }
  ],
  "summary": string
}
"""


# -------------------------------------------------
# Public API
# -------------------------------------------------

async def validate_repo_chunks(
    chunks: list[str],
    contribution_id: str,
) -> A2AComplianceResult:

    try:
        llm_config = await fetch_llm_config()
        llm = build_llm(llm_config)

        validator_agent = create_react_agent(
            model=llm,
            tools=[],
            prompt=SystemMessage(content=A2A_SYSTEM_PROMPT),
        )

    except Exception as e:
        raise RuntimeError(
            f"[{contribution_id}] Failed to initialize validator agent"
        ) from e

    state = {
        "messages": [
            {
                "role": "user",
                "content": f"<REPO_CHUNK {i}>\n{chunk}\n</REPO_CHUNK>",
            }
            for i, chunk in enumerate(chunks)
        ]
    }

    agent_result = await invoke_validator_agent(
        validator_agent,
        state,
        contribution_id,
    )

    return extract_compliance_result(agent_result, contribution_id)

