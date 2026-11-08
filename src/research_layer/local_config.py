"""Local-only secrets for the research CLI and server.

The DeepSeek key is stored under the user's config directory, never in the repository, request
JSON, factor library, logs or the UI. Environment variables take precedence.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_NAME = "DEEPSEEK_API_KEY"


def config_dir() -> Path:
    override = os.environ.get("MAFS_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    # Keep the secret inside the already-gitignored workspace-local directory; writing to
    # ~/.config is not always permitted by the execution sandbox.
    repository_root = Path(__file__).resolve().parents[2]
    return repository_root / ".local"


def config_path() -> Path:
    return config_dir() / "env"


def load_local_env(path: Path | None = None) -> bool:
    """Load only DEEPSEEK_API_KEY if the environment does not already provide it."""
    if os.environ.get(ENV_NAME):
        return True
    target = path or config_path()
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return False
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        if key.strip() == ENV_NAME and value.strip():
            os.environ[ENV_NAME] = value.strip()
            return True
    return False


def has_local_key(path: Path | None = None) -> bool:
    if os.environ.get(ENV_NAME):
        return True
    target = path or config_path()
    try:
        return any(
            line.strip().startswith(f"{ENV_NAME}=") and line.split("=", 1)[1].strip()
            for line in target.read_text(encoding="utf-8").splitlines()
        )
    except FileNotFoundError:
        return False


def set_key(value: str, path: Path | None = None) -> Path:
    key = value.strip()
    if not key:
        raise ValueError("empty key")
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        target.parent.chmod(0o700)
    except OSError:
        pass
    target.write_text(f"{ENV_NAME}={key}\n", encoding="utf-8")
    target.chmod(0o600)
    os.environ[ENV_NAME] = key
    return target


def clear_key(path: Path | None = None) -> bool:
    target = path or config_path()
    try:
        target.unlink()
        return True
    except FileNotFoundError:
        return False
