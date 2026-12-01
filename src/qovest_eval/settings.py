from __future__ import annotations

import os
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


@dataclass(repr=False)
class Secrets:
    base_url: str = field(default="", repr=False)
    cookie: str = field(default="", repr=False)
    cookie_file: Path | None = field(default=None, repr=False)
    workspace_id: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return "Secrets(<redacted>)"


@dataclass
class Settings:
    root: Path
    config: dict[str, Any]
    secrets: Secrets = field(repr=False)

    def path(self, value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else self.root / p


def read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(".env 存在无效配置行")
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def merge(base: dict, patch: dict) -> dict:
    out = deepcopy(base)
    for key, value in patch.items():
        if key not in base:
            raise ValueError(f"未知配置字段: {key}")
        if isinstance(base[key], dict):
            if not isinstance(value, dict):
                raise ValueError(f"配置字段必须为映射: {key}")
            out[key] = merge(base[key], value)
        else:
            if key == "max_active_jobs":
                if value != "all" and type(value) is not int:
                    raise ValueError("max_active_jobs 必须为 all 或正整数")
                out[key] = value
                continue
            if type(value) is not type(base[key]) and not (
                type(base[key]) is float and type(value) is int
            ):
                raise ValueError(f"配置字段类型错误: {key}")
            out[key] = value
    return out


def parse_concurrency(value: str) -> int | str:
    if value == "all":
        return value
    try:
        count = int(value)
    except ValueError:
        raise ValueError("并发数必须为 all 或正整数") from None
    if count <= 0:
        raise ValueError("并发数必须为正数")
    return count


def load_settings(
    config_path: str | None = None, *, root: Path = ROOT, overrides: dict | None = None
) -> Settings:
    root = root.resolve()
    default_path = root / "configs/default.yaml"
    base = yaml.safe_load(default_path.read_text(encoding="utf-8"))
    if not isinstance(base, dict):
        raise ValueError("默认配置必须为映射")
    if config_path:
        path = Path(config_path).expanduser()
        path = path if path.is_absolute() else root / path
        patch = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(patch, dict):
            raise ValueError("配置必须为映射")
        base = merge(base, patch)
    if overrides:
        base = merge(base, overrides)
    for section, values in base.items():
        for key, value in values.items():
            if type(value) in {int, float} and value <= 0:
                raise ValueError(f"配置必须为正数: {section}.{key}")
    if base["run"]["selected_mode"] not in {"auto", "light", "standard", "deep"}:
        raise ValueError("模式必须为 auto / light / standard / deep")
    concurrency = base["run"]["max_active_jobs"]
    if concurrency != "all" and (type(concurrency) is not int or concurrency <= 0):
        raise ValueError("max_active_jobs 必须为 all 或正整数")
    if base["evaluation"]["external_judge_enabled"]:
        raise ValueError("当前版本不启用外部模型评审")
    if base["run"]["condition"] not in {"same_conversation", "fresh_full_history", "latest_only"}:
        raise ValueError("持续研究条件无效")
    if base["evaluation"]["mode"] != "rule":
        raise ValueError("当前仅支持 rule 评分与人工复核")
    if base["monitoring"]["native_scheduler_enabled"]:
        raise ValueError("原生调度尚未验证，请使用 replay 或 client_scheduled")
    if base["monitoring"]["execution_mode"] not in {"replay", "client_scheduled"}:
        raise ValueError("监控模式不支持")
    if base["run"]["max_attempts"] > 3:
        raise ValueError("本轮方案总尝试次数不得超过3次")
    values = read_dotenv(root / ".env")

    def get(key: str) -> str:
        return os.environ[key] if key in os.environ else values.get(key, "")

    cookie, cookie_path = get("API_COOKIE"), get("AUTH_COOKIE_FILE")
    if cookie and cookie_path:
        raise ValueError("API_COOKIE 与 AUTH_COOKIE_FILE 只能配置一个")
    path = Path(cookie_path).expanduser() if cookie_path else None
    if path and not path.is_absolute():
        path = root / path
    return Settings(root, base, Secrets(get("API_BASE_URL"), cookie, path, get("API_WORKSPACE_ID")))
