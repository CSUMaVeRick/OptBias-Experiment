"""Researcher and model configuration loaded only from the project YAML file."""

from pathlib import Path
from urllib.parse import urlsplit

import yaml


CONFIG_PATH = Path(__file__).resolve().with_name("config.yaml")


def _section(name: str) -> dict:
    try:
        document = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, yaml.YAMLError):
        # Parser errors may include the original line containing a credential.
        return {}
    value = document.get(name) if isinstance(document, dict) else None
    return value if isinstance(value, dict) else {}


def admin_password() -> str:
    password = _section("admin").get("password")
    return password if isinstance(password, str) and password.strip() else ""


def preview_model() -> str:
    model = _section("llm").get("model_id")
    return model.strip() if isinstance(model, str) and model.strip() else "preview"


def model_settings() -> tuple[str, str, str]:
    config = _section("llm")
    fields = [config.get(name) for name in ("base_url", "model_id", "api_key")]
    if not all(isinstance(value, str) and value.strip() for value in fields):
        raise ValueError("请在 config.yaml 中配置 llm.base_url、llm.model_id 和 llm.api_key。")
    base, model, key = (value.strip() for value in fields)
    url = urlsplit(base)
    if url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment:
        raise ValueError("请检查 config.yaml 中的 llm.base_url。")
    return base.rstrip("/") + "/chat/completions", model, key
