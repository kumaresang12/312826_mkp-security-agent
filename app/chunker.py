from pathlib import Path

# -----------------------------
# Allowed extensions (language-agnostic)
# -----------------------------
ALLOWED_EXT = {
    ".md", ".json", ".yaml", ".yml",
    ".py", ".go", ".java", ".js", ".cs",
    ".toml", ".ini", ".cfg",
}

# Important filenames without extensions
ALLOWED_FILENAMES = {
    "Dockerfile",
    "dockerfile",
    "requirements.txt",
    "pyproject.toml",
    "package.json",
    "pom.xml",
    "build.gradle",
    "go.mod",
}

# Directories to skip entirely
SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules",
    "dist", "build", "target", "__pycache__",
}

# -----------------------------
# File collection
# -----------------------------
def collect_files(repo_path: Path):
    """
    Collect relevant source, config, and documentation files
    for language-agnostic A2A validation.
    """
    files = []

    for p in sorted(repo_path.rglob("*")):
        if not p.is_file():
            continue

        if any(part in SKIP_DIRS for part in p.parts):
            continue

        if p.suffix.lower() in ALLOWED_EXT or p.name in ALLOWED_FILENAMES:
            files.append(p)

    return files


# -----------------------------
# Chunking
# -----------------------------
def chunk_text(text: str, max_chars: int = 8000):
    """
    Chunk text into LLM-friendly pieces.
    """
    return [
        text[i:i + max_chars]
        for i in range(0, len(text), max_chars)
    ]

