"""材料解析（M14 / W14）：Markdown 与 ipynb → 章节列表。

纪律（Atlas-02 §M14）：
- 只读取文本：章节标题、Markdown 单元、代码单元 source；
- **忽略 ipynb 中已嵌入的执行输出（outputs）与任何活动内容**——夹具中
  恶意的 output 文本绝不进入章节内容，更不会被执行；
- 导入过程零代码执行（nbformat 只读解析，不 run）。

章节约定（夹具与真实材料通用，见 ADR-0014）：
- Markdown：以 `## ` 二级标题分章；章内 `目标：` / `示例：` / `练习：`
  标记行提取三要素；`练习：` 后紧跟 `参考答案：` 或 `评分要点：` 行标注
  客观题答案或开放题要点（`不确定：` 行为不确定项说明）。
- ipynb：按顺序拼接 markdown 与 code 单元 source（忽略 outputs），
  再按同一 Markdown 约定分章。
"""

from __future__ import annotations

from collections.abc import Iterable

import nbformat

from atlas.domain.learning import (
    EXAMPLE_MARKER,
    EXERCISE_MARKER,
    GOAL_MARKER,
    Chapter,
    ExerciseKind,
    LearningError,
    chapter_id_for,
)


def _ipynb_to_markdown(text: str) -> str:
    """ipynb → 拼接后的 markdown 文本。**只取 source，忽略 outputs。**"""
    try:
        notebook = nbformat.reads(text, as_version=4)
    except Exception as exc:  # nbformat 校验失败
        raise LearningError("MATERIAL_PARSE_FAILED", f"ipynb 解析失败：{exc}", 422) from exc
    nbformat.validate(notebook)
    parts: list[str] = []
    for cell in notebook.cells:
        if cell.cell_type == "markdown":
            parts.append(str(cell.source))
        elif cell.cell_type == "code":
            # 只读 source；outputs / execution_count 一律忽略（活动内容纪律）
            parts.append(str(cell.source))
        # 其他类型（raw 等）忽略
    return "\n\n".join(parts)


def _extract_fields(lines: Iterable[str]) -> dict:
    goal = ""
    example_lines: list[str] = []
    exercise = ""
    reference = ""
    rubric: list[str] = []
    uncertain = ""
    kind = ExerciseKind.OBJECTIVE
    section = None  # goal / example / exercise
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith(GOAL_MARKER):
            goal = stripped[len(GOAL_MARKER) :].strip()
            section = "goal"
            continue
        if stripped.startswith(EXAMPLE_MARKER):
            example_lines.append(stripped[len(EXAMPLE_MARKER) :].strip())
            section = "example"
            continue
        if stripped.startswith(EXERCISE_MARKER):
            exercise = stripped[len(EXERCISE_MARKER) :].strip()
            section = "exercise"
            continue
        if section == "example" and stripped.startswith("参考答案："):
            reference = stripped[len("参考答案：") :].strip()
            continue
        if section == "exercise" and stripped.startswith("参考答案："):
            reference = stripped[len("参考答案：") :].strip()
            continue
        if stripped.startswith("评分要点："):
            rubric.append(stripped[len("评分要点：") :].strip())
            kind = ExerciseKind.OPEN
            continue
        if stripped.startswith("不确定："):
            uncertain = stripped[len("不确定：") :].strip()
            continue
        if section == "example" and stripped:
            example_lines.append(stripped)
    if rubric:
        kind = ExerciseKind.OPEN
    elif reference:
        kind = ExerciseKind.OBJECTIVE
    return {
        "goal": goal,
        "example": "\n".join(item for item in example_lines if item),
        "exercise": exercise,
        "reference_answer": reference,
        "rubric": rubric,
        "uncertain": uncertain,
        "exercise_kind": kind,
    }


def split_chapters(markdown_text: str) -> list[tuple[str, list[str]]]:
    """按 `## ` 二级标题分章；返回 (标题, 行列表)。"""
    chapters: list[tuple[str, list[str]]] = []
    current_title: str | None = None
    current_lines: list[str] = []
    in_fence = False
    for line in markdown_text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            if current_title is not None:
                chapters.append((current_title, current_lines))
            current_title = line[3:].strip()
            current_lines = []
            continue
        if current_title is not None:
            current_lines.append(line)
    if current_title is not None:
        chapters.append((current_title, current_lines))
    return chapters


def parse_material(filename: str, text: str) -> list[Chapter]:
    """解析材料为章节列表。filename 以 .ipynb 结尾按 notebook 处理。"""
    if filename.endswith(".ipynb"):
        body = _ipynb_to_markdown(text)
    elif filename.endswith(".md"):
        body = text
    else:
        raise LearningError(
            "MATERIAL_UNSUPPORTED", f"仅支持 .md 与 .ipynb 材料（当前：{filename}）", 422
        )
    raw_chapters = split_chapters(body)
    if not raw_chapters:
        raise LearningError("MATERIAL_NO_CHAPTERS", "材料未包含任何 `## ` 章节，无法建立课节", 422)
    chapters: list[Chapter] = []
    for index, (title, lines) in enumerate(raw_chapters):
        fields = _extract_fields(lines)
        chapters.append(
            Chapter(
                chapter_id=chapter_id_for(index, title),
                title=title,
                **fields,
            )
        )
    return chapters
