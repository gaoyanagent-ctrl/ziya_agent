"""合成资料集加载器（W06 交付物：合成资料集）。

fixtures/knowledge/*.md：frontmatter（doc_id/title/rev/processing）+ 「## 段落 N」
分段的正文。processing 缺失 → 权限元数据缺失（适配器保守取 processing_allowed=False）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from atlas.domain.knowledge import normalize_rev

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "knowledge"
_FRONT_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
_BLOCK_RE = re.compile(r"^## 段落 (\d+)\n", re.MULTILINE)


@dataclass
class FixtureMaterial:
    doc_id: str
    title: str
    rev: str
    processing: str  # allowed / forbidden / missing
    blocks: dict[int, str] = field(default_factory=dict)


def load_materials(directory: Path | None = None) -> dict[str, FixtureMaterial]:
    base = directory or FIXTURES_DIR
    materials: dict[str, FixtureMaterial] = {}
    for path in sorted(base.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        front_match = _FRONT_RE.match(text)
        if front_match is None:
            raise ValueError(f"资料缺少 frontmatter：{path.name}")
        meta: dict[str, str] = {}
        for line in front_match.group(1).splitlines():
            if ":" in line:
                key, _, value = line.partition(":")
                meta[key.strip()] = value.strip()
        doc_id = meta.get("doc_id") or path.stem
        blocks: dict[int, str] = {}
        body = text[front_match.end() :]
        positions = [(m.start(), int(m.group(1))) for m in _BLOCK_RE.finditer(body)]
        for index, (start, number) in enumerate(positions):
            end = positions[index + 1][0] if index + 1 < len(positions) else len(body)
            blocks[number] = body[start:end].split("\n", 1)[1].strip()
        materials[doc_id] = FixtureMaterial(
            doc_id=doc_id,
            title=meta.get("title", doc_id),
            rev=normalize_rev(meta.get("rev", "v1")),
            processing=meta.get("processing", "missing"),
            blocks=blocks,
        )
    if not materials:
        raise ValueError(f"合成资料集为空：{base}")
    return materials


def known_doc_ids(directory: Path | None = None) -> list[str]:
    return sorted(load_materials(directory).keys())
