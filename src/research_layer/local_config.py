"""Provider-specific local secrets; ignored config files never enter research artifacts.

DeepSeek and HKUST have separate files and environment names. Environment values take precedence.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

ENV_NAME = "DEEPSEEK_API_KEY"
KeyProvider = Literal["deepseek", "hkust"]
KEY_NAMES = {"deepseek": ENV_NAME, "hkust": "HKUST_API_KEY"}


def key_name(provider: KeyProvider) -> str:
    if provider not in KEY_NAMES:
        raise ValueError("unknown key provider")
    return KEY_NAMES[provider]


def config_dir() -> Path:
    override = os.environ.get("MAFS_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    # Keep the secret inside the already-gitignored workspace-local directory; writing to
    # ~/.config is not always permitted by the execution sandbox.
    repository_root = Path(__file__).resolve().parents[2]
    return repository_root / ".local"


def config_path(provider: KeyProvider = "deepseek") -> Path:
    key_name(provider)
    return config_dir() / ("hkust.env" if provider == "hkust" else "env")


def load_local_env(path: Path | None = None, *, provider: KeyProvider = "deepseek") -> bool:
    """Load only the selected provider's key; environment values take precedence."""
    name = key_name(provider)
    if os.environ.get(name):
        return True
    target = path or config_path(provider)
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return False
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        if key.strip() == name and value.strip():
            os.environ[name] = value.strip()
            return True
    return False


def has_local_key(path: Path | None = None, *, provider: KeyProvider = "deepseek") -> bool:
    name = key_name(provider)
    if os.environ.get(name):
        return True
    target = path or config_path(provider)
    try:
        return any(
            line.strip().startswith(f"{name}=") and line.split("=", 1)[1].strip()
            for line in target.read_text(encoding="utf-8").splitlines()
        )
    except FileNotFoundError:
        return False


def set_key(value: str, path: Path | None = None, *, provider: KeyProvider = "deepseek") -> Path:
    name = key_name(provider)
    key = value.strip()
    if not key:
        raise ValueError("empty key")
    if any(char.isspace() or ord(char) < 32 for char in key):
        raise ValueError("API key must be one uninterrupted value")
    target = path or config_path(provider)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        target.parent.chmod(0o700)
    except OSError:
        pass
    target.write_text(f"{name}={key}\n", encoding="utf-8")
    target.chmod(0o600)
    os.environ[name] = key
    return target


def clear_key(path: Path | None = None, *, provider: KeyProvider = "deepseek") -> bool:
    target = path or config_path(provider)
    try:
        target.unlink()
        return True
    except FileNotFoundError:
        return False
