"""拾页 MCP 真实适配器（W06）：streamable-http JSON-RPC 客户端。

密钥纪律（Atlas-02 §配置纪律）：令牌只以文件路径出现——构造参数接收 token_file
路径，运行时读取；日志与异常信息绝不包含令牌内容。结果映射为
doc_id、rev、block、title、excerpt、citation、processing_allowed；
权限元数据缺失时 processing_allowed 保守取 False（§M06）。

传输可注入（transport 参数），单元测试以假传输验证映射；真实联调由
scripts/kb_write_probe.py 以可丢弃资料执行（恰好一条 inbox=true、rag=false 笔记）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from atlas.domain.knowledge import (
    BlockContent,
    DocumentMeta,
    InboxNoteReceipt,
    KnowledgeError,
    KnowledgeHit,
    NoteDraft,
    format_citation,
    normalize_rev,
    parse_citation,
)

_BEARER_RE = re.compile(r"Bearer\s+([A-Za-z0-9._~+/=-]{8,})")

Transport = Callable[[str, dict, str], tuple[int, str, dict]]
"""(method, params, token) → (http_status, response_text, response_headers)。"""


def read_token(token_file: str | Path) -> str:
    """从文件读取 Bearer 令牌（支持 Codex config.toml 的 http_headers 行或纯令牌文件）。

    只读取、不回显；文件缺失或格式不符 → 诚实失败（不猜测、不降级）。
    """

    path = Path(token_file)
    if not path.is_file():
        raise KnowledgeError("KB_TOKEN_FILE_MISSING", f"令牌文件不存在：{path}", status=500)
    text = path.read_text(encoding="utf-8")
    match = _BEARER_RE.search(text)
    if match is not None:
        return match.group(1)
    stripped = text.strip()
    if stripped.startswith("kb_") or (stripped and " " not in stripped and len(stripped) >= 16):
        return stripped
    raise KnowledgeError("KB_TOKEN_FORMAT", "令牌文件格式不符（未找到 Bearer 令牌）", status=500)


def _default_transport(endpoint: str, timeout: float) -> Transport:
    import httpx

    def transport(method: str, params: dict, token: str) -> tuple[int, str, dict]:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        response = httpx.post(
            endpoint,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            headers=headers,
            timeout=timeout,
        )
        return response.status_code, response.text, dict(response.headers)

    return transport


class KnowledgeSourceError(KnowledgeError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__("KB_SOURCE_ERROR", message, status=502, retryable=retryable)


class ShiyeMcpSource:
    kind = "shiye-mcp"

    def __init__(
        self,
        *,
        endpoint: str,
        token_file: str,
        transport: Transport | None = None,
        timeout: float = 30.0,
    ):
        if not endpoint:
            raise KnowledgeError("KB_ENDPOINT_MISSING", "拾页端点未配置", status=500)
        self._endpoint = endpoint
        self._token = read_token(token_file)  # 只读文件路径，绝不记录内容
        self._transport = transport or _default_transport(endpoint, timeout)

    def _call(self, tool: str, arguments: dict) -> Any:
        """tools/call 并解析结果文本；失败诚实抛出（不含令牌）。"""

        status, body, _headers = self._transport(
            "tools/call", {"name": tool, "arguments": arguments}, self._token
        )
        if status >= 400:
            raise KnowledgeSourceError(f"拾页 MCP 调用 {tool} 失败：HTTP {status}", retryable=True)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise KnowledgeSourceError(f"拾页 MCP 响应非 JSON（{tool}）") from exc
        if "error" in payload:
            message = payload["error"].get("message", "未知")
            raise KnowledgeSourceError(f"拾页 MCP 错误（{tool}）：{message}")
        content = payload.get("result", {}).get("content", [])
        texts = [item.get("text", "") for item in content if item.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return {"text": joined}

    @staticmethod
    def _processing_allowed(item: dict) -> bool:
        """权限元数据映射：显式允许才为 True；缺失/未知 → 保守 False（§M06）。"""

        value = item.get("processing_allowed")
        if isinstance(value, bool):
            return value
        meta = item.get("permission") or item.get("meta") or {}
        return bool(isinstance(meta, dict) and meta.get("processing_allowed") is True)

    def search(self, *, project_id: str, query: str, limit: int = 20) -> list[KnowledgeHit]:
        result = self._call("kb_search", {"query": query, "limit": min(limit, 20)})
        items = result.get("items") or result.get("results") or []
        hits: list[KnowledgeHit] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            doc_id = str(item.get("doc_id") or item.get("id") or "")
            rev = normalize_rev(str(item.get("rev") or item.get("version") or ""))
            block = int(item.get("block") or 0)
            if not doc_id or not rev:
                continue
            hits.append(
                KnowledgeHit(
                    doc_id=doc_id,
                    rev=rev,
                    block=block,
                    title=str(item.get("title") or ""),
                    excerpt=str(item.get("excerpt") or item.get("content") or ""),
                    processing_allowed=self._processing_allowed(item),
                )
            )
        return hits

    def get_block(self, citation: str) -> BlockContent | None:
        doc_id, rev, block = parse_citation(citation)
        result = self._call("kb_get_block", {"doc_id": doc_id, "rev": rev, "block": block})
        if result.get("missing") or not result.get("content"):
            return None
        return BlockContent(
            doc_id=doc_id,
            rev=normalize_rev(str(result.get("rev") or rev)),
            block=block,
            content=str(result["content"]),
        )

    def get_document(self, doc_id: str) -> DocumentMeta | None:
        result = self._call("kb_get_document", {"doc_id": doc_id})
        if result.get("missing"):
            return None
        return DocumentMeta(
            doc_id=doc_id,
            title=str(result.get("title") or ""),
            current_rev=normalize_rev(str(result.get("rev") or "")),
        )

    def create_inbox_note(self, draft: NoteDraft) -> InboxNoteReceipt:
        """创建收件箱条目：默认 rag=false、inbox=true（§M06；不自动更新或删除原文）。"""

        # 真实拾页 kb_create_note 的 tags 为字符串类型（2026-12-28 联调确认）
        result = self._call(
            "kb_create_note",
            {
                "title": draft.title,
                "body": draft.body,
                "source": draft.source,
                "tags": ",".join(draft.tags),
                "inbox": True,
                "rag": False,
            },
        )
        doc_id = str(result.get("doc_id") or result.get("id") or "")
        rev = normalize_rev(str(result.get("rev") or result.get("version") or ""))
        if not doc_id:
            raise KnowledgeSourceError("收件箱条目创建成功但未返回文档 ID（无法确认）")
        return InboxNoteReceipt(doc_id=doc_id, rev=rev)


__all__ = ["ShiyeMcpSource", "KnowledgeSourceError", "read_token", "format_citation"]
