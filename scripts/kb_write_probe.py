"""拾页写路径联调探针（W06 / AT06 交付物：联调回执）。

纪律：
- 令牌只从文件路径读取（默认 ~/.codex/config.toml 的 http_headers Bearer 行），
  绝不打印、绝不入库；
- 恰好创建一条可丢弃笔记（inbox=true、rag=false），回读验证后删除清理；
- 删除失败时打印文档 ID 提醒人工清理；
- 必须显式 --execute 才执行写入（防误触）。

用法：uv run python scripts/kb_write_probe.py --execute
回执：stdout 输出 JSON（doc_id、rev、验证与清理结果），不含任何密钥。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

DEFAULT_TOKEN_FILE = "~/.codex/config.toml"
DEFAULT_ENDPOINT = "https://knowledge.naturedao.tech/mcp"
NOTE_TITLE = "Atlas W06 联调可丢弃资料（可删除）"
NOTE_BODY = (
    "本条目为 Atlas 项目 W06/AT06 知识与记忆工单的写路径联调资料，属可丢弃测试资料："
    "创建目的：验证 kb_create_note 写路径（inbox=true、rag=false）；"
    "生命周期：创建、回读验证、删除清理；"
    "如见到此条目而未被清理，可直接删除，无业务价值。"
)
NOTE_TAGS = "atlas-w06-disposable,可丢弃"  # 拾页 kb_create_note 的 tags 为字符串类型


def _bearer_re():
    import re

    return re.compile(r"Bearer\s+([A-Za-z0-9._~+/=-]{8,})")


def read_token(token_file: str) -> str:
    path = Path(token_file).expanduser()
    if not path.is_file():
        print(json.dumps({"ok": False, "error": f"令牌文件不存在：{path}"}, ensure_ascii=False))
        sys.exit(2)
    match = _bearer_re().search(path.read_text(encoding="utf-8"))
    if match is None:
        print(
            json.dumps(
                {"ok": False, "error": "令牌文件格式不符（未找到 Bearer 令牌）"}, ensure_ascii=False
            )
        )
        sys.exit(2)
    return match.group(1)  # 只使用，不打印


class McpClient:
    def __init__(self, endpoint: str, token: str):
        self._endpoint = endpoint
        self._token = token
        self._session_id: str | None = None
        self._id = 0
        self._client = httpx.Client(timeout=30.0)

    def _headers(self) -> dict:
        headers = {
            "Authorization": f"Bearer {self._token}",  # 只使用，不打印
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _post(self, payload: dict, *, notify: bool = False) -> dict:
        response = self._client.post(self._endpoint, json=payload, headers=self._headers())
        if response.status_code >= 400:
            raise RuntimeError(f"MCP HTTP {response.status_code}（{payload.get('method')}）")
        session = response.headers.get("mcp-session-id") or response.headers.get("Mcp-Session-Id")
        if session:
            self._session_id = session
        if notify:
            return {}
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    data = json.loads(line[5:].strip())
                    if "result" in data or "error" in data:
                        return data
            return {}
        return response.json()

    def initialize(self) -> dict:
        self._id += 1
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "atlas-w06-probe", "version": "1.0"},
                },
            }
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, notify=True)
        return result

    def call_tool(self, name: str, arguments: dict) -> dict:
        self._id += 1
        data = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        if "error" in data:
            raise RuntimeError(f"MCP 错误（{name}）：{data['error']}")
        content = data.get("result", {}).get("content", [])
        texts = [item.get("text", "") for item in content if item.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return {"text": joined}


def main() -> None:
    parser = argparse.ArgumentParser(description="拾页写路径联调探针（恰好一条可丢弃笔记）")
    parser.add_argument("--execute", action="store_true", help="显式确认执行写入（防误触）")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    args = parser.parse_args()
    if not args.execute:
        print(
            json.dumps(
                {"ok": False, "error": "需要 --execute 显式确认（防误触写入）"}, ensure_ascii=False
            )
        )
        sys.exit(1)
    token = read_token(args.token_file)
    receipt: dict = {"ok": True, "endpoint": args.endpoint, "note_title": NOTE_TITLE}
    client = McpClient(args.endpoint, token)
    try:
        client.initialize()
        created = client.call_tool(
            "kb_create_note",
            {
                "title": NOTE_TITLE,
                "body": NOTE_BODY,
                "tags": NOTE_TAGS,
                "inbox": True,
                "rag": False,
            },
        )
        doc_id = str(created.get("doc_id") or created.get("id") or "")
        rev = str(created.get("rev") or created.get("version") or "")
        receipt["created"] = {"doc_id": doc_id, "rev": rev, "inbox": True, "rag": False}
        if not doc_id:
            receipt["ok"] = False
            receipt["error"] = f"创建未返回文档 ID：{json.dumps(created, ensure_ascii=False)[:300]}"
            print(json.dumps(receipt, ensure_ascii=False))
            sys.exit(3)
        # 回读验证（恰好一条：以标题定位）
        listed = client.call_tool("kb_list_documents", {"limit": 50})
        items = listed.get("items") or listed.get("documents") or []
        matches = [
            item for item in items if isinstance(item, dict) and item.get("title") == NOTE_TITLE
        ]
        receipt["verify_count"] = len(matches)
        # 删除清理（自建可丢弃资料；失败则提醒人工清理）
        try:
            client.call_tool("kb_delete_document", {"doc_id": doc_id})
            receipt["cleanup"] = "deleted"
        except Exception as exc:  # 清理失败不隐藏：如实呈现并给出人工指引
            receipt["cleanup"] = f"failed: {exc}"
            receipt["manual_cleanup_hint"] = f"请手动删除文档 {doc_id}（标题：{NOTE_TITLE}）"
    except Exception as exc:
        receipt["ok"] = False
        receipt["error"] = str(exc)[:300]
    finally:
        client._client.close()
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    sys.exit(0 if receipt["ok"] else 3)


if __name__ == "__main__":
    main()
