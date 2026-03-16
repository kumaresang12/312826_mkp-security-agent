# app/mcp_client.py

import asyncio
import base64
import io
import json
import zipfile
import logging
import tempfile
import os
import subprocess
from pathlib import Path
from typing import Dict, Optional, Any, Tuple
from urllib.parse import urlparse

from langchain_mcp_adapters.client import MultiServerMCPClient

# =========================================================
# Logging configuration
# =========================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger(__name__)

# =========================================================
# MCP configuration (your deployed service)
# =========================================================
MCP_SERVERS = {
    "SCM_MCP": {
        "url": os.getenv("MCP_SCM_URL"),
        "transport": "streamable_http",
    }
}

logger.info("Using MCP servers: %s", MCP_SERVERS)

# =========================================================
# Helpers
# =========================================================
def parse_repo_url(repo_url: str) -> Tuple[str, str, str]:
    """
    Parse incoming repo_url and return:

      base_url: e.g., https://github.com
      repo:     org/repo
      scm_type: github or gitlab

    Supports:
      - https://github.com/org/repo
      - https://github.com/org/repo.git
      - https://<host>/gitlab/group/repo.git
      - enterprise GitHub URLs
    """
    if not repo_url or not isinstance(repo_url, str):
        raise ValueError("repo_url is required")

    parsed = urlparse(repo_url)

    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid repo_url (missing scheme/host): {repo_url}")

    path = (parsed.path or "").strip("/")

    # -----------------------------
    # GitLab detection
    # -----------------------------
    if "/gitlab/" in parsed.path:
        scm_type = "gitlab"
        base_url = f"{parsed.scheme}://{parsed.netloc}/gitlab"

        repo = parsed.path.split("/gitlab/", 1)[1]
        repo = repo.replace(".git", "").strip("/")

        if not repo:
            raise ValueError(f"Invalid GitLab repo_url: {repo_url}")

        return base_url, repo, scm_type

    # -----------------------------
    # Default GitHub-style parsing
    # -----------------------------
    scm_type = "github"
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    repo = path.replace(".git", "")
    parts = repo.split("/")

    if len(parts) < 2:
        raise ValueError(f"Invalid repo_url (expected org/repo): {repo_url}")

    repo = f"{parts[0]}/{parts[1]}"
    return base_url, repo, scm_type


# =========================================================
# ZIP extraction from MCP response (ROBUST)
# =========================================================
def extract_zip_base64(response: Any) -> str:
    """
    Recursively extract zip_base64 from MCP responses.
    Supports:
      - dict
      - list
      - JSON string
      - MCP text wrapper
    """

    def walk(obj: Any) -> Optional[str]:

        # JSON string → parse
        if isinstance(obj, str):
            try:
                obj = json.loads(obj)
            except json.JSONDecodeError:
                return None

        # List → scan children
        if isinstance(obj, list):
            for item in obj:
                found = walk(item)
                if found:
                    return found
            return None

        # MCP wrapper {type:text, text:"..."}
        if isinstance(obj, dict) and obj.get("type") == "text":
            return walk(obj.get("text"))

        # Direct zip_base64 field
        if isinstance(obj, dict):

            if isinstance(obj.get("zip_base64"), str):
                return obj["zip_base64"]

            data = obj.get("data")
            if isinstance(data, dict) and isinstance(data.get("zip_base64"), str):
                return data["zip_base64"]

            zip_section = obj.get("zip_base64")
            if isinstance(zip_section, dict):
                nested = zip_section.get("data")
                if isinstance(nested, dict) and isinstance(nested.get("zip_base64"), str):
                    return nested["zip_base64"]

        return None

    zip_b64 = walk(response)

    if not zip_b64:
        raise RuntimeError(f"ZIP base64 data not found in MCP response: {response}")

    return zip_b64


# =========================================================
# Mask credentials for logs
# =========================================================
def _mask_auth_url(url: str) -> str:
    """
    Prevent leaking PAT in logs:
      https://user:token@host/repo.git → https://***:***@host/repo.git
    """
    if "://" in url and "@" in url:
        scheme, rest = url.split("://", 1)
        creds, hostpath = rest.split("@", 1)
        return f"{scheme}://***:***@{hostpath}"
    return url


# =========================================================
# ASYNC MCP REPO DOWNLOAD (ONLY download_repo_zip)
# =========================================================
async def clone_repo_via_mcp(
    *,
    repo_url: str,
    token: str,
    base_dir: Path,
    contribution_id: str,
    validation_id: str,
    branch: str = "main",
    mcp_servers: Optional[Dict] = None,
) -> Path:
    """
    Download and extract repository ZIP using MCP tool:
      download_repo_zip

    Tool input must be:
      {scm_type, base_url, repo, branch, token}
    """

    logger.info(
        "MCP download start | contribution_id=%s validation_id=%s branch=%s",
        contribution_id,
        validation_id,
        branch,
    )

    # Parse repo URL
    base_url, repo, scm_type = parse_repo_url(repo_url)

    logger.info(
        "Parsed repo_url | scm_type=%s base_url=%s repo=%s",
        scm_type,
        base_url,
        repo,
    )

    # Workspace
    workspace = base_dir / f"{contribution_id}_{validation_id}_repo"
    workspace.mkdir(parents=True, exist_ok=True)

    logger.info("Workspace prepared | path=%s", workspace)

    # MCP Client
    client = MultiServerMCPClient(mcp_servers or MCP_SERVERS)

    tools_list = await client.get_tools()
    tools = {tool.name: tool for tool in tools_list}

    if "download_repo_zip" not in tools:
        raise RuntimeError("download_repo_zip tool not found in MCP server")

    download_zip_tool = tools["download_repo_zip"]

    # Call MCP tool
    logger.info("Calling MCP download_repo_zip...")

    response = await download_zip_tool.ainvoke(
        {
            "scm_type": scm_type,
            "base_url": base_url,
            "repo": repo,
            "branch": branch,
            "token": token,
        }
    )

    # Extract zip
    zip_base64 = extract_zip_base64(response)
    logger.info("ZIP extracted | size=%d", len(zip_base64))

    # Decode + extract
    zip_bytes = base64.b64decode(zip_base64)

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        z.extractall(workspace)

    logger.info("ZIP extracted successfully | path=%s", workspace)

    return workspace


# =========================================================
# FALLBACK: Direct Git Clone
# =========================================================
def clone_repo_fallback(
    *,
    repo_url: str,
    git_username: str,
    git_pat: str,
    branch: str,
    base_dir: Path,
    contribution_id: str,
) -> Path:

    logger.warning("Fallback to direct git clone | repo_url=%s", repo_url)

    tmp_dir = Path(
        tempfile.mkdtemp(prefix=f"{contribution_id}_fallback_", dir=str(base_dir))
    )

    username = (git_username or "").strip() or "oauth2"

    # Inject credentials
    if repo_url.startswith("https://"):
        auth_url = repo_url.replace(
            "https://", f"https://{username}:{git_pat}@", 1
        )
    else:
        auth_url = repo_url.replace(
            "http://", f"http://{username}:{git_pat}@", 1
        )

    cmd = ["git", "clone", "--branch", branch, "--", auth_url, str(tmp_dir)]

    masked_cmd = cmd.copy()
    masked_cmd[-2] = _mask_auth_url(masked_cmd[-2])

    logger.info("Running fallback clone | cmd=%s", " ".join(masked_cmd))

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )

    if proc.returncode != 0:
        raise RuntimeError(
            f"Fallback git clone failed:\n{proc.stderr}"
        )

    logger.info("Fallback clone successful | path=%s", tmp_dir)
    return tmp_dir


# =========================================================
# SYNC WRAPPER USED BY main.py
# =========================================================
def load_repo(
    *,
    contribution_id: str,
    validation_id: str,
    repo_url: str,
    git_username: str,
    git_pat: str,
    branch: str,
    base_dir: Path = Path(tempfile.gettempdir()),
    mcp_servers: Optional[Dict] = None,
) -> Path:
    """
    Sync wrapper:

    1. Try MCP download_repo_zip
    2. If MCP fails → fallback git clone
    """

    logger.info(
        "load_repo | contribution_id=%s validation_id=%s",
        contribution_id,
        validation_id,
    )

    # 1) MCP download
    try:
        return asyncio.run(
            clone_repo_via_mcp(
                repo_url=repo_url,
                token=git_pat,
                base_dir=base_dir,
                contribution_id=contribution_id,
                validation_id=str(validation_id),
                branch=branch,
                mcp_servers=mcp_servers,
            )
        )

    except Exception as e:
        logger.error(
            "MCP download failed → switching to fallback git clone | error=%s",
            str(e),
            exc_info=True,
        )

    # 2) Fallback clone
    return clone_repo_fallback(
        repo_url=repo_url,
        git_username=git_username,
        git_pat=git_pat,
        branch=branch,
        base_dir=base_dir,
        contribution_id=contribution_id,
    )

