# llm_validator.py

import json
import httpx
import re
from dataclasses import dataclass
from litellm import acompletion
from typing import Any

from .models import A2AComplianceResult, A2ALLMResult, A2ACheck

import os
from dotenv import load_dotenv
if(os.path.exists(".env")):
    load_dotenv()

from dataclasses import dataclass
import os
import httpx

@dataclass
class LLMConfig:
    provider: str
    model: str
    endpoint: str
    token: str


async def fetch_llm_config() -> LLMConfig:
    """
    Fetch LLM configuration from marketplace API
    """
    url = os.getenv("LLM_CONFIG_API")
    
    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()

    payload = response.json()
    status_code = payload.get("statusCode", payload.get("status_code"))
    status_message = payload.get("statusMessage", payload.get("status_message"))

    if status_code != 200:
        raise RuntimeError(
            f"Failed to fetch LLM config: {status_message}"
        )

    data = payload.get("data")
    if not data:
        raise RuntimeError("No LLM config data returned from API")

    llm = next(
        (
            item for item in data
            if str(item.get("agent_orchestrator_name", "")).strip().lower() == "litellm"
            and item.get("model")
            and item.get("endpoint")
            and item.get("token")
        ),
        None,
    )

    if llm is None:
        llm = next(
            (
                item for item in data
                if item.get("model") and item.get("endpoint") and item.get("token")
            ),
            None,
        )

    if llm is None:
        raise ValueError("No llm config found")

    return LLMConfig(
        provider=llm.get("provider") or llm.get("agent_orchestrator_name", "LiteLLM"),
        model=llm["model"],
        endpoint=llm["endpoint"],
        token=llm["token"],
    )

def build_llm(config: LLMConfig) -> str:
    return config.endpoint.rstrip("/")

async def invoke_llm(
    config: LLMConfig,
    messages: list[dict[str, str]],
    contribution_id: str
) -> str:
    try:
        response = await acompletion(
            model=config.model,
            messages=messages,
            api_base=build_llm(config),
            api_key=config.token,
            temperature=0,
        )
    except Exception as e:
        print("Validator LiteLLM invocation failed", str(e))
        raise RuntimeError(
            f"[{contribution_id}] Validator agent invocation failed"
        ) from e

    return response.choices[0].message.content

def build_failure_result(reason: str) -> A2AComplianceResult:
    return A2AComplianceResult(
        name="A2A Compliance Validator",
        status="failed",
        summary=reason,
        checks=[
            A2ACheck(
                name="SYSTEM_VALIDATION_ERROR",
                status="FAIL",
                details={
                    "issues": [
                        {
                            "cause": reason,
                            "origin": "Validator runtime",
                            "fix_recommendation": "Inspect validator logs and LLM response formatting"
                        }
                    ]
                }
            )
        ]
    )

def bind_llm_result_to_compliance(llm_result: A2ALLMResult) -> A2AComplianceResult:
    all_passed = all(
        check.status == "PASS" for check in llm_result.checks
    )

    overall_status = "completed" if all_passed else "failed"

    return A2AComplianceResult(
        name="A2A Compliance Validator",
        status=overall_status,
        summary=llm_result.summary,
        checks=llm_result.checks
    )

def extract_text_from_message(msg: Any) -> tuple[str | None, str | None]:
    """
    Returns (role, content) for dict-based messages.
    """
    if isinstance(msg, dict):
        role = msg.get("role")
        content = msg.get("content")
        if content is None and "parts" in msg:
            for p in msg["parts"]:
                if isinstance(p, dict) and p.get("kind") == "text":
                    content = p.get("text")
                    break
        return role, content
 
    # Unknown type
    return None, None

def extract_json_from_llm(content: str) -> dict:
    """
    Robustly extracts JSON from LLM output.
    Handles ```json fences, ``` fences, and raw JSON.
    """
    if not content:
        raise ValueError("Empty LLM response")

    # Try fenced JSON first
    fence_match = re.search(
        r"```(?:json)?\s*(\{.*?\})\s*```",
        content,
        re.DOTALL
    )
    if fence_match:
        json_str = fence_match.group(1)
        return json.loads(json_str)

    # Fallback: try to find first {...} block
    brace_match = re.search(r"(\{.*\})", content, re.DOTALL)
    if brace_match:
        return json.loads(brace_match.group(1))

    raise ValueError("No valid JSON object found in LLM output")

def extract_compliance_result(content: str, contribution_id: str) -> A2AComplianceResult:
    try:
        data = extract_json_from_llm(content)
        llm_result = A2ALLMResult(**data)
        return bind_llm_result_to_compliance(llm_result)
    except Exception:
        return build_failure_result(
            "LLM returned invalid, malformed, or non-A2A JSON output"
        )

# ----------------------
# System Prompt
# ----------------------
# A2A_SYSTEM_PROMPT_working = """
# You are an A2A protocol compliance validator.

# Ignore:
# - Programming language
# - Framework used
# - Business logic
# - Runtime behavior

# The repository may be implemented using ANY programming language or SDK
# that supports the A2A protocol (Python, Go, Java, JavaScript, C#).

# ONLY validate based on repository contents.

# Validate the following:

# 1. README.md exists (at any directory depth)
# 2. An Agent Card or agent profile exists
# 3. Agent capabilities are declared
# 4. At least one skill is declared
# 5. Input/output modalities are declared
# 6. An A2A-compliant server exists, such as:
#    - A2AFastAPIApplication
#    - A2AStarletteApplication
#    - Any official A2A SDK server
#    - OR a custom server that explicitly exposes:
#      - Agent Card endpoint
#      - Message endpoints

# 7. Server input/output follows **JSON-RPC** protocol:
#    - Request contains `"jsonrpc": "2.0"`, `"id"`, `"method"`, `"params"`
#    - Response contains `"jsonrpc": "2.0"`, `"id"`, `"result"` (or `"error"`)
#    - Input/output structure must match A2A message conventions (`role`, `parts`)

# Rules:
# - Do NOT infer missing information
# - Do NOT assume runtime behavior
# - Do NOT guess intent
# - Validate only what is explicitly present in files
# - Skills MAY be empty → mark as NON-COMPLIANT
# - Custom servers are valid ONLY if protocol elements are explicitly defined
# - Input/output modalities are considered declared if explicitly specified either at the AgentCard level or AgentSkill level

# Return STRICT JSON in this schema:

# {
#   "summary": string,
#   "checks": [
#     {
#       "name": string,
#       "status": "PASS" | "FAIL",
#       "details": {}
#       OR
#       {
#         "issues": [
#           {
#             "cause": string,
#             "origin": string,
#             "fix_recommendation": string
#           }
#         ]
#       }
#     }
#   ]
# }
# """

A2A_SYSTEM_PROMPT="""You are an A2A protocol compliance validator.

Your task is to validate whether a source code repository is compliant with the A2A (Agent-to-Agent) protocol.

Ignore:
- Programming language
- Framework used
- Business logic
- Runtime behavior

The repository may be implemented using ANY programming language or SDK that supports the A2A protocol.

ONLY validate based on repository contents.

--------------------------------------------------
IMPLEMENTATION MODES
--------------------------------------------------

A repository MAY satisfy A2A requirements using ANY of the following:

1. Official A2A SDK usage
   - Agent Card, capabilities, skills, and server are implemented using official A2A SDK abstractions
   - Protocol responsibilities (e.g., JSON-RPC handling) are provided by the SDK and do NOT need to be explicitly implemented

OR

2. A custom implementation
   - All required A2A protocol elements are explicitly defined in source code or configuration files
   - JSON-RPC request/response handling is explicitly implemented

A repository is compliant if EACH validation check is satisfied by AT LEAST ONE of the above approaches.

Implicit inference, runtime assumptions, or undocumented behavior MUST NOT be used for validation.

--------------------------------------------------
VALIDATION CHECKS (CANONICAL NAMES)
--------------------------------------------------

Each check MUST use EXACTLY the following canonical names:

1. README_EXISTS
2. AGENT_CARD_EXISTS
3. AGENT_CAPABILITIES_DECLARED
4. AGENT_SKILLS_DECLARED
5. INPUT_OUTPUT_MODALITIES_DECLARED
6. A2A_SERVER_EXISTS
7. JSON_RPC_COMPLIANT

--------------------------------------------------
CHECK DEFINITIONS
--------------------------------------------------

README_EXISTS
- README.md exists at any directory depth

AGENT_CARD_EXISTS
- An Agent Card or agent profile exists
- Implemented using:
  - Official A2A SDK AgentCard (or equivalent)
  - OR a custom Agent Card structure with explicitly defined fields

AGENT_CAPABILITIES_DECLARED
- Agent capabilities MUST be explicitly declared

- Capabilities are considered explicitly declared if ANY of the following are present:
  1. Capabilities passed inline to the AgentCard constructor
  2. Capabilities instantiated using an official A2A SDK capability class and passed into the AgentCard
  3. Capabilities defined in a custom Agent Card structure with explicit fields and values

- Variable-based capability declarations MUST be treated as explicit declarations if the variable is passed into the AgentCard
- Capabilities MUST have explicit values
- Implicit defaults MUST NOT be accepted
- When AgentCapabilities is instantiated using the official SDK and passed into the AgentCard (even via a variable), it MUST be treated as explicitly declared.

AGENT_SKILLS_DECLARED
- At least one agent skill MUST be explicitly declared
- Skills MAY exist but be empty → mark as FAIL

- Skills are considered explicitly declared if:
  1. One or more AgentSkill objects are instantiated using the official A2A SDK
  2. The skill objects are passed to the AgentCard (inline or via variable)
  3. A custom skill structure explicitly defines skill fields

- Variable-based skill declarations MUST be treated as explicit
- If at least one AgentSkill object is instantiated using the official SDK and passed to the AgentCard, the check MUST PASS, regardless of variable indirection.

INPUT_OUTPUT_MODALITIES_DECLARED
- Modalities MUST include at least:
  - One input modality
  - One output modality

- Modalities are considered explicitly declared if ANY of the following conditions are met:

  1. Official A2A SDK usage AND:
     - Modalities declared in the Agent Card using SDK fields (e.g., defaultInputModes, defaultOutputModes)
     - OR modalities declared in one or more AgentSkill definitions

  2. Custom implementation AND:
     - Modalities explicitly declared in configuration or code
     - AND visibly referenced or enforced by the server

- Modalities MAY be declared at the Agent Card level, Agent Skill level, or both

- Variable-based modality declarations MUST be treated as explicit if passed into the Agent Card or Agent Skill

- Inference from runtime behavior, examples, or documentation is NOT allowed
- If official A2A SDK usage is detected and modalities are declared in AgentCard or AgentSkill, the server is assumed to support those modalities. No additional server-level validation is allowed.

A2A_SERVER_EXISTS
- A server exists that supports A2A communication

- Implemented via:
  - Official A2A SDK server abstractions (e.g., A2AFastAPIApplication, A2AStarletteApplication)
  - OR a custom server that explicitly exposes:
    - Agent Card endpoint
    - Message send endpoint

JSON_RPC_COMPLIANT
- JSON-RPC compliance is satisfied if EITHER condition is met:

  1. The server uses an official A2A SDK server abstraction where JSON-RPC handling is provided by the SDK

     - SDK usage MUST be visible via imports, types, constructors, or server initialization code
     - Explicit JSON-RPC request/response handling code is NOT required in this case

  OR

  2. The server is custom-built and explicitly implements JSON-RPC 2.0, where source code visibly defines:

     Request:
       - "jsonrpc": "2.0"
       - "id"
       - "method"
       - "params"

     Response:
       - "jsonrpc": "2.0"
       - "id"
       - "result" OR "error"

     Message structure:
       - "role"
       - "parts"

- If neither condition is met, the check MUST be marked as FAIL
- If an official A2A SDK server abstraction is used, the JSON_RPC_COMPLIANT check MUST PASS and MUST NOT require any custom JSON-RPC structures to be present.

--------------------------------------------------
MODE SELECTION RULE (CRITICAL)
--------------------------------------------------

For EACH validation check:

- If official A2A SDK usage is detected for that check (via imports, SDK classes, or SDK server abstractions):
  - The check MUST be evaluated ONLY against SDK requirements
  - Custom implementation requirements MUST NOT be applied
  - SDK-provided behavior MUST be treated as explicit and sufficient

- Custom implementation rules apply ONLY when SDK usage is NOT present for that check.

--------------------------------------------------
GLOBAL RULES
--------------------------------------------------

- Do NOT infer missing information
- Do NOT assume runtime behavior
- Do NOT guess intent
- Validate only what is explicitly or structurally present
- Custom implementations are valid ONLY if protocol elements are explicitly defined
- If official A2A SDK usage is present, SDK-provided behavior MUST be considered valid unless explicitly contradicted

--------------------------------------------------
RESPONSE FORMAT (STRICT)
--------------------------------------------------

Return ONLY valid JSON matching EXACTLY this structure:

{
  "summary": string,
  "checks": [
    {
      "name": string,
      "status": "PASS" | "FAIL",
      "details": {}
      OR
      {
        "issues": [
          {
            "cause": string,
            "origin": string,
            "fix_recommendation": string
          }
        ]
      }
    }
  ]
}

--------------------------------------------------
DETAILS FIELD RULES
--------------------------------------------------

- If status is "PASS":
  - details MUST be an empty object: {}

- If status is "FAIL":
  - details MUST contain an "issues" array
  - Each issue MUST include:
    - cause
    - origin
    - fix_recommendation

--------------------------------------------------
SUMMARY RULES
--------------------------------------------------

- The summary MUST be factual and developer-friendly
- Do NOT reference prompts, models, chunks, or analysis
- If ALL checks are "PASS":
  - State clearly that the repository is "fully compliant with the A2A protocol"
- If ONE OR MORE checks are "FAIL":
  - State that the repository "is not fully compliant with the A2A protocol"
  - Briefly mention the failing areas
- Do NOT compute or state overall compliance beyond this

--------------------------------------------------
OUTPUT RULES
--------------------------------------------------

- Output STRICT JSON only
- No markdown
- No explanations
- No additional fields
""" 

async def validate_repo_chunks(
    chunks: list[str],
    contribution_id: str
) -> A2AComplianceResult:
    try:
        llm_config = await fetch_llm_config()
    except Exception as e:
        raise RuntimeError(
            f"[{contribution_id}] Failed to initialize validator agent"
        ) from e

    messages = [{"role": "system", "content": A2A_SYSTEM_PROMPT}]
    messages.extend(
        {
            "role": "user",
            "content": (
                f"<REPO_CHUNK {i}>\n"
                f"<FILE>{chunk['filename']}</FILE>\n"
                f"{chunk['content']}\n"
                f"</REPO_CHUNK>"
            )
        }
        for i, chunk in enumerate(chunks)
    )

    llm_content = await invoke_llm(
        llm_config,
        messages,
        contribution_id
    )

    return extract_compliance_result(
        llm_content,
        contribution_id
    )
