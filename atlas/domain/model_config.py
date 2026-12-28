"""模型配置领域规则（M04 扩展 / W16）：供应商与用途路由的校验与默认值。

纪律：
- 密钥只以文件路径出现，页面与 API 绝不读取/回显密钥内容；
- 供应商类别（private_net/cloud）决定隐私出口边界（W04 冻结口径），
  配置页不允许绕过；
- 用途路由是「偏好」：最终选择仍经 W04 隐私过滤与质量排序，配置不能
  把私有任务强制路由到云供应商。
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

# 用途清单（任务 kind + 系统用途）；路由表按 purpose 字符串键控
DEFAULT_PURPOSES: tuple[str, ...] = (
    "chat",
    "research",
    "knowledge",
    "build",
    "learn",
    "summary",
    "notify",
)

PROVIDER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_MODELS = 32
MAX_NOTES_LENGTH = 500


class ModelConfigError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def validate_provider_id(value: str) -> str:
    value = (value or "").strip()
    if not PROVIDER_ID_PATTERN.match(value):
        raise ModelConfigError(
            "VALIDATION_ERROR",
            "provider id 须为 1–64 位小写字母/数字/下划线/连字符（首字符字母或数字）",
            422,
        )
    return value


def validate_base_url(value: str) -> str:
    value = (value or "").strip()
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        raise ModelConfigError("VALIDATION_ERROR", "base_url 非法", 422) from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ModelConfigError("VALIDATION_ERROR", "base_url 须为 http/https 绝对地址", 422)
    return value


def validate_models(value: list[str]) -> list[str]:
    models = [str(item).strip() for item in value if str(item).strip()]
    if not models:
        raise ModelConfigError("VALIDATION_ERROR", "至少配置一个模型 id", 422)
    if len(models) > MAX_MODELS:
        raise ModelConfigError("VALIDATION_ERROR", f"模型数上限 {MAX_MODELS}", 422)
    if len(set(models)) != len(models):
        raise ModelConfigError("VALIDATION_ERROR", "模型 id 重复", 422)
    return models


def validate_kind(value: str) -> str:
    if value not in ("private_net", "cloud"):
        raise ModelConfigError("VALIDATION_ERROR", "kind 仅支持 private_net / cloud", 422)
    return value


def validate_quality(value: float) -> float:
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise ModelConfigError("VALIDATION_ERROR", "quality_score 须为数字", 422) from exc
    if not 0.0 <= score <= 10.0:
        raise ModelConfigError("VALIDATION_ERROR", "quality_score 范围 0–10", 422)
    return score


def validate_api_key_file(value: str) -> str:
    """只校验路径形态；绝不读取文件内容（密钥纪律）。"""
    value = (value or "").strip()
    if not value:
        return ""
    if "\n" in value or len(value) > 500:
        raise ModelConfigError("VALIDATION_ERROR", "api_key_file 非法", 422)
    return value


def validate_notes(value: str) -> str:
    value = (value or "").strip()
    if len(value) > MAX_NOTES_LENGTH:
        raise ModelConfigError("VALIDATION_ERROR", f"notes 上限 {MAX_NOTES_LENGTH} 字符", 422)
    return value


def validate_purpose(value: str) -> str:
    value = (value or "").strip()
    if not value or len(value) > 64 or not re.match(r"^[a-z0-9_-]+$", value):
        raise ModelConfigError(
            "VALIDATION_ERROR", "purpose 须为 1–64 位小写字母/数字/下划线/连字符", 422
        )
    return value


def validate_price(price: dict) -> dict:
    """价格标注（可选）：input/output 为每百万 token 单价（非负数字）。"""
    result: dict = {}
    for key in ("input", "output"):
        value = price.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ModelConfigError("VALIDATION_ERROR", f"price.{key} 须为数字", 422) from exc
        if number < 0:
            raise ModelConfigError("VALIDATION_ERROR", f"price.{key} 不得为负", 422)
        result[key] = number
    currency = price.get("currency")
    if currency is not None:
        currency = str(currency).strip()
        if not currency or len(currency) > 16:
            raise ModelConfigError("VALIDATION_ERROR", "price.currency 非法", 422)
        result["currency"] = currency
    version = price.get("version")
    if version is not None:
        version = str(version).strip()
        if len(version) > 64:
            raise ModelConfigError("VALIDATION_ERROR", "price.version 非法", 422)
        result["version"] = version
    return result
