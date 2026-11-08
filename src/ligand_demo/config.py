"""由入口和设置接口调用：集中加载、校验及保存配置，不执行 tool call。"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Optional, Union
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EDITABLE = ("base_url", "model", "api_key", "offline_only")


@dataclass(frozen=True)
class Settings:
    """不可变配置快照；密钥不进入 repr，更新通过新快照发布。"""

    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    api_key: str = field(default="", repr=False)
    timeout_s: float = 60
    temperature: float = 0.3
    max_tokens: int = 4000
    host: str = "127.0.0.1"
    port: int = 8000
    offline_only: bool = False
    mock: bool = False
    web_dir: Path = PROJECT_ROOT / "web"
    prompts_dir: Path = PROJECT_ROOT / "prompts"
    data_dir: Path = PROJECT_ROOT / "web" / "data"

    def validate(self) -> Settings:
        for name in ("base_url", "model", "api_key", "host"):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"配置项 {name} 必须是字符串")
        try:
            url = urlsplit(self.base_url)
            valid_url = url.scheme in ("http", "https") and bool(url.hostname)
            url.port
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ValueError("接口地址需为有效的 http:// 或 https:// 地址")
        if not self.model.strip() or not self.host.strip():
            raise ValueError("模型名称和监听地址不能为空")
        for name, low, high in (("port", 1, 65535), ("max_tokens", 1, None)):
            value = getattr(self, name)
            if type(value) is not int or value < low or (high is not None and value > high):
                raise ValueError(f"配置项 {name} 超出允许的整数范围")
        for name in ("timeout_s", "temperature"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"配置项 {name} 必须是有限数值")
        if self.timeout_s <= 0:
            raise ValueError("timeout_s 必须大于 0")
        if not 0 <= self.temperature <= 2:
            raise ValueError("temperature 必须在 0 到 2 之间")
        for name in ("offline_only", "mock"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"配置项 {name} 必须是布尔值")
        return self

    def is_offline(self) -> bool:
        # 模拟模型不需要密钥，优先于 offline_only。
        return not self.mock and (self.offline_only or not self.api_key)


def load_settings(
    config_path: Optional[Union[str, Path]],
    cli_overrides: Optional[Mapping[str, Any]] = None,
) -> Settings:
    """默认值 < JSON < 环境变量 < CLI；未传 CLI 值不能覆盖文件配置。"""
    values: dict[str, Any] = {}
    if config_path and Path(config_path).exists():
        try:
            loaded = json.loads(Path(config_path).read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError("配置文件不是有效的 JSON") from error
        if not isinstance(loaded, dict):
            raise ValueError("配置文件必须是 JSON 对象")
        names = {item.name for item in fields(Settings)}
        values.update({key: value for key, value in loaded.items() if key in names})
    if "DEEPSEEK_API_KEY" in os.environ:
        values["api_key"] = os.environ["DEEPSEEK_API_KEY"]
    values.update({key: value for key, value in (cli_overrides or {}).items() if value is not None})
    for name in ("web_dir", "prompts_dir", "data_dir"):
        if name in values:
            if not isinstance(values[name], (str, Path)):
                raise ValueError(f"配置项 {name} 必须是路径")
            path = Path(values[name])
            values[name] = path if path.is_absolute() else PROJECT_ROOT / path
    return Settings(**values).validate()


def mask(key: str) -> str:
    return "" if not key else (key[:3] + "…" + key[-4:] if len(key) > 10 else "已设置")


def public_config(settings: Settings, path: Optional[Path]) -> dict[str, Any]:
    """给前端看的配置：密钥只给掩码。"""
    return dict(
        base_url=settings.base_url,
        model=settings.model,
        offline_only=settings.offline_only,
        has_key=bool(settings.api_key),
        key_masked=mask(settings.api_key),
        config_file=str(path) if path else None,
    )


def update_settings(settings: Settings, body: Mapping[str, Any]) -> Settings:
    """页面提交的设置：api_key 为 None/缺省表示不改，空串表示清除。"""
    changes: dict[str, Any] = {}
    for name in ("base_url", "model"):
        value = str(body.get(name) or "").strip()
        if value:
            if name == "base_url" and not value.startswith(("http://", "https://")):
                raise ValueError("接口地址需以 http:// 或 https:// 开头")
            changes[name] = value
    if "api_key" in body and body["api_key"] is not None:
        changes["api_key"] = str(body["api_key"]).strip()
    if "offline_only" in body:
        changes["offline_only"] = bool(body["offline_only"])
    return replace(settings, **changes).validate()


def save_settings(settings: Settings, path: Path) -> None:
    """只回写页面可编辑字段；保留用户文件中的其他字段。"""
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    saved.update({name: getattr(settings, name) for name in EDITABLE})
    path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
