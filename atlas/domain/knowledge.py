"""知识与记忆领域契约（M06 / W06，§M06 冻结）。

端口结果映射为 doc_id、rev、block、title、excerpt、citation、processing_allowed；
引用形如 kb://personal/{doc_id}/v{rev}/b{block}。检索命中不代表获准送入模型：
processing_allowed 为 False（含权限元数据缺失时的保守取值）的段落绝不进入任何
模型上下文，仅向有权用户展示受限结果（引用可定位、正文不外显）。

记忆候选带项目、来源、置信依据、有效期；用户确认后可召回；更正采用
supersedes_id；撤销后立即排除并清除派生缓存。首版不自动更新或删除原文。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

# 检索与召回冻结口径（§M06）
MAX_SEARCH_HITS = 20  # 最多取 20 条
FIRST_ROUND_MAX_BLOCKS = 6  # 首轮最多 6 段（送入模型上下文的段落上限）
CITATION_PREFIX = "kb://personal/"
_CITATION_RE = re.compile(r"^kb://personal/(?P<doc_id>[^/]+)/v(?P<rev>[^/]+)/b(?P<block>\d+)$")


class CitationError(ValueError):
    """引用格式非法或无法解析（无证据时说明无法确认，绝不猜测）。"""


def format_citation(doc_id: str, rev: str, block: int) -> str:
    if not doc_id or not rev:
        raise CitationError("引用缺少 doc_id 或 rev")
    if block < 0:
        raise CitationError("段落序号不得为负")
    return f"{CITATION_PREFIX}{doc_id}/v{normalize_rev(rev)}/b{block}"


def normalize_rev(rev: str) -> str:
    """版本号归一化：去掉前导 v（引用格式固定为 v{rev}，内部一律存裸版本号）。"""

    return rev[1:] if rev.startswith("v") and len(rev) > 1 else rev


def parse_citation(citation: str) -> tuple[str, str, int]:
    """解析引用 → (doc_id, rev, block)；非法格式抛 CitationError。"""

    match = _CITATION_RE.match(citation.strip())
    if match is None:
        raise CitationError(f"引用格式非法：{citation!r}")
    return match.group("doc_id"), match.group("rev"), int(match.group("block"))


@dataclass(frozen=True)
class KnowledgeHit:
    """检索命中（适配器映射结果）。processing_allowed=False 的段落不进模型。"""

    doc_id: str
    rev: str
    block: int
    title: str
    excerpt: str
    processing_allowed: bool

    @property
    def citation(self) -> str:
        return format_citation(self.doc_id, self.rev, self.block)


@dataclass(frozen=True)
class BlockContent:
    """段落回读结果（get_block 输出）。"""

    doc_id: str
    rev: str
    block: int
    content: str

    @property
    def citation(self) -> str:
        return format_citation(self.doc_id, self.rev, self.block)


@dataclass(frozen=True)
class BlockReadback:
    """生成答案前的回读裁决：版本一致 → 引用可定位；不一致 → 注明变化。"""

    citation: str
    current_rev: str
    version_matched: bool
    content: str
    note: str = ""


@dataclass(frozen=True)
class DocumentMeta:
    """文档元数据（get_document 输出；不含正文）。"""

    doc_id: str
    title: str
    current_rev: str


@dataclass(frozen=True)
class NoteDraft:
    """笔记草稿：展示来源、标题、正文和标签；客户确认前不产生任何写入。"""

    draft_id: str
    source: str
    title: str
    body: str
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class InboxNoteReceipt:
    """收件箱条目回执：默认 rag=false、inbox=true，返回文档 ID 和版本。"""

    doc_id: str
    rev: str
    rag: bool = False
    inbox: bool = True


class MemoryState(StrEnum):
    PROPOSED = "proposed"  # 候选：用户确认后可召回
    CONFIRMED = "confirmed"  # 已确认：可召回
    REVOKED = "revoked"  # 已撤销：立即排除并清除派生缓存
    SUPERSEDED = "superseded"  # 被更正的新版本取代


_MEMORY_TRANSITIONS: dict[MemoryState, set[MemoryState]] = {
    MemoryState.PROPOSED: {MemoryState.CONFIRMED, MemoryState.REVOKED},
    MemoryState.CONFIRMED: {MemoryState.REVOKED, MemoryState.SUPERSEDED},
    MemoryState.REVOKED: set(),
    MemoryState.SUPERSEDED: set(),
}


class InvalidMemoryTransitionError(ValueError):
    """非法记忆状态迁移（终态不可再变）。"""


def valid_memory_transition(current: MemoryState, target: MemoryState) -> bool:
    return target in _MEMORY_TRANSITIONS[current]


@dataclass
class MemoryRecord:
    """记忆（app.memories，迁移 0008；Atlas-02 §5：项目、状态、来源、更正、有效期）。"""

    memory_id: str
    project_id: str
    owner_id: str
    content: str
    source_ref: str  # 来源
    confidence_basis: str  # 置信依据
    state: MemoryState = MemoryState.PROPOSED
    supersedes_id: str | None = None  # 更正指向的旧记忆
    expires_at: datetime | None = None  # 有效期
    version: int = 1  # 内容版本（If-Match 乐观并发）
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def is_recallable(self, now: datetime) -> bool:
        """可召回 = 已确认且未过期。"""

        return self.state is MemoryState.CONFIRMED and not (
            self.expires_at is not None and now >= self.expires_at
        )


@dataclass(frozen=True)
class MemoryRetentionScope:
    """删除时的保留范围说明（检查点、备份到期与原始资料的独立保留范围）。"""

    checkpoints: str
    backup_expiry: str
    original_material: str


@dataclass
class SearchOutcome:
    """检索结果：允许送入模型的命中 + 受限结果（仅引用可定位）+ 可召回记忆。"""

    allowed_hits: list[KnowledgeHit] = field(default_factory=list)
    restricted: list[KnowledgeHit] = field(default_factory=list)  # 正文已遮蔽
    recalled_memories: list[MemoryRecord] = field(default_factory=list)
    query: str = ""
    project_id: str = ""

    def model_context(self) -> str:
        """首轮模型上下文：仅 processing_allowed 命中，最多 6 段（带引用）。

        受限段落（processing_allowed=False）绝不出现在此——这是「受限段落未进入
        任何模型」的唯一出口，图编排与答案生成必须经此构造上下文。
        """

        allowed = [hit for hit in self.allowed_hits if hit.processing_allowed]
        blocks: list[str] = []
        for hit in allowed[:FIRST_ROUND_MAX_BLOCKS]:
            blocks.append(f"[{hit.citation}] {hit.title}：{hit.excerpt}")
        memory_lines = [f"[memory:{mem.memory_id}] {mem.content}" for mem in self.recalled_memories]
        parts = blocks + memory_lines
        return "\n".join(parts)


class KnowledgeError(Exception):
    """知识服务错误基类。"""

    def __init__(self, code: str, message: str, *, status: int = 400, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
