"""学习助手领域模型（M14 / W14；Atlas-02 §M14 冻结口径）。

纪律：
- 材料只读取文本（章节 / Markdown / 代码 source），忽略已嵌入执行输出与
  活动内容；导入绝不自动执行代码（判题沙箱另行获准，见 W09 纪律）。
- lesson 以 (material_name, material_rev, chapter) 定位；材料版本变化必须
  显示差异并确认进度映射，绝不静默错位。
- 客观题用参考答案判分；开放题记录评分要点并注明不确定项，不假装判分。
- 第二次回答覆盖正确进度但保留全部历史（attempts 只增不减）。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

SCHEMA_VERSION = "w14-1"

# 材料中章节内标记（夹具约定，见 ADR-0014）
GOAL_MARKER = "目标："
EXAMPLE_MARKER = "示例："
EXERCISE_MARKER = "练习："


class LearningError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class ExerciseKind:
    OBJECTIVE = "objective"  # 客观题：参考答案判分
    OPEN = "open"  # 开放题：评分要点 + 不确定项


@dataclass(frozen=True)
class Chapter:
    """课节：目标 → 示例 → 一道练习。"""

    chapter_id: str  # 材料内稳定标识（章节序号 + 标题规范化）
    title: str
    goal: str
    example: str
    exercise: str
    exercise_kind: str = ExerciseKind.OBJECTIVE
    reference_answer: str = ""  # 客观题参考答案
    rubric: list[str] = field(default_factory=list)  # 开放题评分要点
    uncertain: str = ""  # 开放题不确定项说明

    def to_dict(self) -> dict:
        return {
            "chapter_id": self.chapter_id,
            "title": self.title,
            "goal": self.goal,
            "example": self.example,
            "exercise": self.exercise,
            "exercise_kind": self.exercise_kind,
            "reference_answer": self.reference_answer,
            "rubric": list(self.rubric),
            "uncertain": self.uncertain,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Chapter:
        return cls(
            chapter_id=str(data["chapter_id"]),
            title=str(data["title"]),
            goal=str(data.get("goal", "")),
            example=str(data.get("example", "")),
            exercise=str(data.get("exercise", "")),
            exercise_kind=str(data.get("exercise_kind", ExerciseKind.OBJECTIVE)),
            reference_answer=str(data.get("reference_answer", "")),
            rubric=[str(item) for item in data.get("rubric", [])],
            uncertain=str(data.get("uncertain", "")),
        )


@dataclass(frozen=True)
class AttemptRecord:
    """一次作答历史（只增不减）。"""

    attempt_no: int
    chapter_id: str
    answer: str
    correct: bool | None  # None = 开放题不自动判分
    feedback: str
    at: str  # RFC3339 UTC

    def to_dict(self) -> dict:
        return {
            "attempt_no": self.attempt_no,
            "chapter_id": self.chapter_id,
            "answer": self.answer,
            "correct": self.correct,
            "feedback": self.feedback,
            "at": self.at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> AttemptRecord:
        correct = data.get("correct")
        return cls(
            attempt_no=int(data["attempt_no"]),
            chapter_id=str(data["chapter_id"]),
            answer=str(data["answer"]),
            correct=None if correct is None else bool(correct),
            feedback=str(data.get("feedback", "")),
            at=str(data["at"]),
        )


# 课节状态
NOT_STARTED = "not_started"
IN_PROGRESS = "in_progress"
COMPLETED = "completed"
SKIPPED = "skipped"


class LessonStatus:
    ACTIVE = "active"
    COMPLETED = "completed"
    MATERIAL_CHANGED = "material_changed"  # 材料已换版，等待确认进度映射


class MaterialChange:
    """材料换版差异（章节级）：绝不静默错位。"""

    def __init__(
        self,
        added: list[str],
        removed: list[str],
        changed: list[str],
        mapping: dict[str, str | None],
    ):
        self.added = added
        self.removed = removed
        self.changed = changed
        # 旧 chapter_id → 新 chapter_id（None = 无对应，需用户决定）
        self.mapping = mapping

    @property
    def requires_confirmation(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def to_dict(self) -> dict:
        return {
            "added": list(self.added),
            "removed": list(self.removed),
            "changed": list(self.changed),
            "mapping": dict(self.mapping),
            "requires_confirmation": self.requires_confirmation,
        }


def material_fingerprint(text: str) -> str:
    """材料指纹：规范化（去首尾空白）后 SHA-256。"""
    normalized = "\n".join(line.rstrip() for line in text.strip().splitlines() if line.strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def chapter_id_for(index: int, title: str) -> str:
    """章节稳定标识：序号 + 标题（规范化空白）。同标题同序号 → 同 ID。"""
    normalized = " ".join(title.split())
    return f"ch-{index + 1:03d}-{normalized}"


def grade_answer(chapter: Chapter, answer: str) -> tuple[bool | None, str]:
    """判题：客观题对照参考答案；开放题给评分要点并注明不确定项。

    绝不执行答案中的代码（判题沙箱属 W09 纪律，未获准不调用）。
    """
    trimmed = answer.strip()
    if not trimmed:
        return None, "答案为空，请作答后再提交。"
    if chapter.exercise_kind == ExerciseKind.OBJECTIVE:
        if not chapter.reference_answer:
            raise LearningError(
                "LESSON_REFERENCE_MISSING",
                "客观题缺少参考答案，无法判分（材料缺陷，请修订教材）",
                422,
            )
        correct = trimmed.casefold() == chapter.reference_answer.strip().casefold()
        if correct:
            return True, "回答正确。"
        return False, f"回答不正确。参考答案：{chapter.reference_answer}"
    # 开放题：不自动判分，展示评分要点
    points = "；".join(chapter.rubric) if chapter.rubric else "（未提供评分要点）"
    feedback = f"开放题不自动判分。评分要点：{points}"
    if chapter.uncertain:
        feedback += f"。不确定项：{chapter.uncertain}"
    return None, feedback


def build_change(old: list[Chapter], new: list[Chapter]) -> MaterialChange:
    """材料换版差异：按章节序号与标题计算增/删/改与进度映射。

    映射规则：同序号且同标题 → 直接映射；同序号但标题变化 → 标记 changed
    且映射为 None（需用户确认）；新增章节无映射来源；删除章节列出待确认。
    """
    old_by_index = {index: chapter for index, chapter in enumerate(old)}
    new_by_index = {index: chapter for index, chapter in enumerate(new)}
    added: list[str] = []
    removed: list[str] = []
    changed: list[str] = []
    mapping: dict[str, str | None] = {}
    for index in sorted(set(old_by_index) | set(new_by_index)):
        old_chapter = old_by_index.get(index)
        new_chapter = new_by_index.get(index)
        if old_chapter is not None and new_chapter is None:
            removed.append(old_chapter.chapter_id)
            mapping[old_chapter.chapter_id] = None
            continue
        if old_chapter is None and new_chapter is not None:
            added.append(new_chapter.chapter_id)
            continue
        assert old_chapter is not None and new_chapter is not None
        if old_chapter.title == new_chapter.title:
            mapping[old_chapter.chapter_id] = new_chapter.chapter_id
        else:
            changed.append(old_chapter.chapter_id)
            mapping[old_chapter.chapter_id] = None
    return MaterialChange(added, removed, changed, mapping)
