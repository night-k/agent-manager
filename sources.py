"""从本机切换软件、客户端配置和环境变量读取供应商凭证。

返回值只给额度查询使用，不得写入页面、日志或 git。
读取顺序：CC Switch → 其他本机软件 → 客户端配置 → 环境变量。
某一家已经找到凭证后，后面的来源不再覆盖。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path

import local_os

SECRET_GROUPS = ("glm", "kimi", "minimax")
TOKEN_KEYS = (
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "api_key",
    "apiKey",
    "OPENAI_API_KEY",
)
BASE_KEYS = (
    "ANTHROPIC_BASE_URL",
    "api_base_url",
    "baseUrl",
    "base_url",
    "OPENAI_BASE_URL",
)
ENV_TOKEN_MAP = {
    "glm": ("ZHIPU_API_KEY", "GLM_API_KEY", "BIGMODEL_API_KEY", "ZAI_API_KEY"),
    "kimi": ("KIMI_API_KEY", "MOONSHOT_API_KEY", "KIMI_CODING_API_KEY"),
    "minimax": ("MINIMAX_API_KEY", "MINIMAX_TOKEN"),
}
SOURCE_LABELS = {
    "cc-switch-db": "CC Switch 数据库",
    "cc-switch-files": "CC Switch 供应商文件",
    "claude-code-router": "Claude Code Router",
    "claude-settings": "Claude Code 配置",
    "claude-desktop": "Claude Desktop 配置",
    "codex-config": "Codex 配置",
    "environment": "环境变量",
}


def _read_json(path: Path) -> dict | list | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _first_text(payload: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def classify_provider(base: str = "", name: str = "") -> str | None:
    text = f"{base} {name}".lower()
    if any(mark in text for mark in ("bigmodel", "z.ai", "zhipu", "glm")):
        return "glm"
    if any(mark in text for mark in ("kimi.com", "moonshot", "kimi")):
        return "kimi"
    if "minimax" in text:
        return "minimax"
    return None


def _remember(secrets: dict[str, dict], group_id: str | None, token: str, base: str, source: str) -> None:
    if group_id not in SECRET_GROUPS or not token or group_id in secrets:
        return
    secrets[group_id] = {"token": token, "base": base or "", "source": source}


def _from_mapping(secrets: dict[str, dict], payload: dict, source: str, name: str = "") -> None:
    env = payload.get("env") if isinstance(payload.get("env"), dict) else payload
    if not isinstance(env, dict):
        return
    token = _first_text(env, TOKEN_KEYS)
    base = _first_text(env, BASE_KEYS)
    group_id = classify_provider(base, name or str(payload.get("name") or ""))
    _remember(secrets, group_id, token, base, source)


def _load_cc_switch_db(secrets: dict[str, dict]) -> None:
    path = local_os.cc_switch_db()
    if not path.exists():
        return
    try:
        con = sqlite3.connect(local_os.sqlite_ro_uri(path), uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT id, name, settings_config FROM providers").fetchall()
        con.close()
    except sqlite3.Error:
        return
    skip_ids = {
        "zai",
        "zhipu-glm-openclaw",
        "kimi",
        "minimax",
        "deepseek",
    }
    id_map = {
        "zhipu-glm-claude": "glm",
        "zhipu-glm-claude-desktop": "glm",
        "kimi-code": "kimi",
        "kimi-code-desktop": "kimi",
        "minimax-m4": "minimax",
    }
    for row in rows:
        provider_id = row["id"]
        if provider_id in skip_ids:
            continue
        try:
            cfg = json.loads(row["settings_config"] or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(cfg, dict):
            continue
        env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
        token = _first_text(env, TOKEN_KEYS) or _first_text(cfg, TOKEN_KEYS)
        base = _first_text(env, BASE_KEYS) or _first_text(cfg, BASE_KEYS)
        group_id = id_map.get(provider_id) or classify_provider(base, str(row["name"] or provider_id))
        _remember(secrets, group_id, token, base, "cc-switch-db")


def _load_cc_switch_files(secrets: dict[str, dict]) -> None:
    folder = local_os.cc_switch_providers_dir()
    if not folder.exists():
        return
    for path in sorted(folder.glob("*.json")):
        payload = _read_json(path)
        if isinstance(payload, dict):
            _from_mapping(secrets, payload, "cc-switch-files", path.stem)


def _load_claude_router(secrets: dict[str, dict]) -> None:
    payload = _read_json(local_os.claude_code_router_config())
    if not isinstance(payload, dict):
        return
    providers = payload.get("Providers") or payload.get("providers") or []
    if not isinstance(providers, list):
        return
    for item in providers:
        if isinstance(item, dict):
            _from_mapping(secrets, item, "claude-code-router", str(item.get("name") or ""))


def _load_claude_settings(secrets: dict[str, dict]) -> None:
    payload = _read_json(local_os.claude_settings_path())
    if isinstance(payload, dict):
        _from_mapping(secrets, payload, "claude-settings")


def _load_claude_desktop(secrets: dict[str, dict]) -> None:
    payload = _read_json(local_os.claude_desktop_config_path())
    if isinstance(payload, dict):
        _from_mapping(secrets, payload, "claude-desktop")
        env = payload.get("env")
        if isinstance(env, dict):
            _from_mapping(secrets, {"env": env}, "claude-desktop")


def _load_codex_config(secrets: dict[str, dict]) -> None:
    path = local_os.codex_config_path()
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    token_match = re.search(r'ANTHROPIC_AUTH_TOKEN\s*=\s*"([^"]+)"', text)
    base_match = re.search(r'ANTHROPIC_BASE_URL\s*=\s*"([^"]+)"', text)
    token = token_match.group(1).strip() if token_match else ""
    base = base_match.group(1).strip() if base_match else ""
    _remember(secrets, classify_provider(base), token, base, "codex-config")


def _load_environment(secrets: dict[str, dict]) -> None:
    token = (os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    base = (os.environ.get("ANTHROPIC_BASE_URL") or "").strip()
    _remember(secrets, classify_provider(base), token, base, "environment")
    for group_id, keys in ENV_TOKEN_MAP.items():
        for key in keys:
            value = (os.environ.get(key) or "").strip()
            if value:
                _remember(secrets, group_id, value, "", "environment")
                break


def load_provider_secrets() -> dict[str, dict]:
    secrets: dict[str, dict] = {}
    _load_cc_switch_db(secrets)
    _load_cc_switch_files(secrets)
    _load_claude_router(secrets)
    _load_claude_settings(secrets)
    _load_claude_desktop(secrets)
    _load_codex_config(secrets)
    _load_environment(secrets)
    return secrets


def probe_local_sources() -> list[dict]:
    rows = [
        ("cc-switch-db", local_os.cc_switch_db()),
        ("cc-switch-files", local_os.cc_switch_providers_dir()),
        ("claude-code-router", local_os.claude_code_router_config()),
        ("claude-settings", local_os.claude_settings_path()),
        ("claude-desktop", local_os.claude_desktop_config_path()),
        ("codex-config", local_os.codex_config_path()),
    ]
    result = []
    for source_id, path in rows:
        result.append(
            {
                "id": source_id,
                "name": SOURCE_LABELS[source_id],
                "found": path.exists(),
            }
        )
    env_found = any((os.environ.get(key) or "").strip() for keys in ENV_TOKEN_MAP.values() for key in keys)
    env_found = env_found or bool((os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY") or "").strip())
    result.append({"id": "environment", "name": SOURCE_LABELS["environment"], "found": env_found})
    return result


def secret_source_summary(secrets: dict[str, dict] | None = None) -> dict[str, str]:
    payload = secrets if secrets is not None else load_provider_secrets()
    summary = {}
    for group_id in SECRET_GROUPS:
        source = (payload.get(group_id) or {}).get("source") or ""
        summary[group_id] = SOURCE_LABELS.get(source, "未找到")
    return summary
