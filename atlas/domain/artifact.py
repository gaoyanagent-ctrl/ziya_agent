"""项目与成果领域规则（M10 / W10）。

纯标准库，无框架与网络依赖（分层规则：domain 不依赖 ports/adapters）。
契约来源：Atlas-02 §4 M10、§5 数据设计（artifacts/sources）、§6 API 契约。
"""

from __future__ import annotations

import re
import uuid

# 上传默认单文件上限 25 MiB（Atlas-02 §4 M10）
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

# 文件名仅作展示：拒绝路径穿越、绝对路径与控制字符（ADR-0003）
_FORBIDDEN_NAME_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# 用 \Z 而非 $：Python 正则的 $ 会放行末尾换行符（安全边界）
_OBJECT_KEY_RE = re.compile(r"^[0-9a-f]{32}\Z")
MAX_FILENAME_LENGTH = 255


def validate_filename(name: str) -> str:
    """校验上传文件名，返回规范化展示名。

    拒绝：空名、超长、路径分隔符、相对路径引用（. 与 ..）、控制字符。
    文件名只用于展示与下载附件名，对象存储键由服务端生成。
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("文件名不能为空")
    if len(name) > MAX_FILENAME_LENGTH:
        raise ValueError(f"文件名长度不得超过 {MAX_FILENAME_LENGTH}")
    if _FORBIDDEN_NAME_CHARS.search(name):
        raise ValueError("文件名不得包含控制字符")
    if "/" in name or "\\" in name:
        raise ValueError("文件名不得包含路径分隔符")
    parts = re.split(r"[/\\]", name)
    if any(part in (".", "..") for part in parts):
        raise ValueError("文件名不得包含路径穿越")
    return name.strip()


def validate_size(size: int) -> None:
    """上传大小校验：超限抛出 ValueError（应用层映射为 413）。"""
    if size < 0:
        raise ValueError("上传大小不能为负")
    if size > MAX_UPLOAD_BYTES:
        raise ValueError(f"上传文件超过 {MAX_UPLOAD_BYTES} 字节上限")


def new_object_key() -> str:
    """服务端生成对象键：随机 32 位十六进制，不含用户输入（Atlas-02 §4 M10）。"""
    return uuid.uuid4().hex


def validate_object_key(key: str) -> bool:
    """对象键白名单校验；存储适配器与回收作业共用。"""
    return bool(_OBJECT_KEY_RE.match(key))
