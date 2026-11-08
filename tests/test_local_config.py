"""The API key is resolved from a local file, never the repository."""

import os
import stat

from research_layer import local_config


def test_local_key_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("MAFS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    path = local_config.set_key("sk-local-test")
    assert path == tmp_path / "config" / "env"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert local_config.has_local_key()
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert local_config.load_local_env()
    assert os.environ["DEEPSEEK_API_KEY"] == "sk-local-test"
    assert local_config.clear_key()
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert not local_config.load_local_env()


def test_environment_takes_precedence(tmp_path, monkeypatch):
    monkeypatch.setenv("MAFS_CONFIG_DIR", str(tmp_path / "config"))
    local_config.set_key("sk-file")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    assert local_config.load_local_env()
    assert os.environ["DEEPSEEK_API_KEY"] == "sk-env"
