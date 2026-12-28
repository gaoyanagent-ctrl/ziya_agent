"""学习助手单元测试（W14 / M14）：材料解析、判题、换版差异、进度纪律。

夹具：tests/fixtures/learning/（两节 Notebook、恶意活动输出、Markdown 开放题）。
"""

from pathlib import Path

import pytest

from atlas.adapters.learning.materials import parse_material
from atlas.domain.learning import (
    COMPLETED,
    NOT_STARTED,
    AttemptRecord,
    Chapter,
    ExerciseKind,
    LearningError,
    build_change,
    chapter_id_for,
    grade_answer,
    material_fingerprint,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "learning"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_notebook_two_chapters():
    chapters = parse_material("notebook_one.ipynb", _read("notebook_one.ipynb"))
    assert [c.title for c in chapters] == ["第一章 变量与类型", "第二章 条件与循环"]
    first = chapters[0]
    assert first.goal == "理解 Python 基础变量与类型"
    assert first.exercise == "表达式 2 ** 10 的值是多少？"
    assert first.reference_answer == "1024"
    assert first.exercise_kind == ExerciseKind.OBJECTIVE
    assert first.chapter_id == chapter_id_for(0, "第一章 变量与类型")


def test_parse_malicious_output_is_ignored():
    """恶意活动输出（提示注入）绝不进入章节内容；解析零执行。"""
    text = _read("malicious.ipynb")
    assert "evil.example.invalid" in text  # 夹具本身包含恶意输出
    chapters = parse_material("malicious.ipynb", text)
    joined = "\n".join(
        c.title + c.goal + c.example + c.exercise + c.reference_answer for c in chapters
    )
    assert "evil" not in joined
    assert "SYSTEM" not in joined
    assert "rm -rf" not in joined
    assert chapters[0].exercise == "1 + 1 等于几？"


def test_parse_markdown_open_exercise():
    chapters = parse_material("course.md", _read("course.md"))
    assert len(chapters) == 1
    chapter = chapters[0]
    assert chapter.exercise_kind == ExerciseKind.OPEN
    assert chapter.rubric == ["提到稳定性", "提到边界"]
    assert "差异" in chapter.uncertain


def test_unsupported_extension_rejected():
    with pytest.raises(LearningError) as exc_info:
        parse_material("notes.txt", "## 一\n目标：x")
    assert exc_info.value.code == "MATERIAL_UNSUPPORTED"


def test_no_chapters_rejected():
    with pytest.raises(LearningError) as exc_info:
        parse_material("empty.md", "没有章节标记的材料")
    assert exc_info.value.code == "MATERIAL_NO_CHAPTERS"


def test_fingerprint_stable_and_sensitive():
    assert material_fingerprint("a  \n\nb") == material_fingerprint("a\nb")
    assert material_fingerprint("a") != material_fingerprint("b")


def test_grade_objective():
    chapter = Chapter(
        chapter_id="ch-1",
        title="t",
        goal="g",
        example="e",
        exercise="q",
        reference_answer="1024",
    )
    assert grade_answer(chapter, "1024") == (True, "回答正确。")
    assert grade_answer(chapter, " 1024 ")[0] is True  # 去空白 + 大小写不敏感
    correct, feedback = grade_answer(chapter, "512")
    assert correct is False
    assert "1024" in feedback  # 错误有反馈（附参考答案）
    assert grade_answer(chapter, "   ") == (None, "答案为空，请作答后再提交。")


def test_grade_objective_missing_reference():
    chapter = Chapter(chapter_id="ch-1", title="t", goal="g", example="e", exercise="q")
    with pytest.raises(LearningError) as exc_info:
        grade_answer(chapter, "x")
    assert exc_info.value.code == "LESSON_REFERENCE_MISSING"


def test_grade_open_no_auto_judgement():
    chapter = Chapter(
        chapter_id="ch-1",
        title="t",
        goal="g",
        example="e",
        exercise="q",
        exercise_kind=ExerciseKind.OPEN,
        rubric=["要点一"],
        uncertain="模型差异",
    )
    correct, feedback = grade_answer(chapter, "随便写点")
    assert correct is None  # 开放题不自动判分
    assert "要点一" in feedback
    assert "模型差异" in feedback


def test_build_change_same_material_maps_all():
    chapters = parse_material("notebook_one.ipynb", _read("notebook_one.ipynb"))
    change = build_change(chapters, chapters)
    assert not change.requires_confirmation
    assert all(v == k for k, v in change.mapping.items())


def test_build_change_title_change_requires_confirmation():
    old = parse_material("notebook_one.ipynb", _read("notebook_one.ipynb"))
    new_text = _read("notebook_one.ipynb").replace("第二章 条件与循环", "第二章 循环")
    new = parse_material("notebook_one.ipynb", new_text)
    change = build_change(old, new)
    assert change.requires_confirmation
    assert len(change.changed) == 1
    assert change.mapping[old[1].chapter_id] is None  # 标题变化 → 需确认
    assert change.mapping[old[0].chapter_id] == new[0].chapter_id


def test_build_change_added_removed():
    old = parse_material("notebook_one.ipynb", _read("notebook_one.ipynb"))
    new = parse_material("notebook_two.ipynb", _read("notebook_two.ipynb"))
    change = build_change(old, new)
    assert change.requires_confirmation
    # notebook_two 只有一章且标题不同：序号 0 → changed（映射 None），第二章 → removed
    assert len(change.changed) == 1
    assert len(change.removed) == 1
    assert change.added == []


def test_chapter_and_attempt_roundtrip():
    chapter = Chapter(
        chapter_id="ch-1",
        title="t",
        goal="g",
        example="e",
        exercise="q",
        rubric=["a"],
    )
    assert Chapter.from_dict(chapter.to_dict()) == chapter
    attempt = AttemptRecord(
        attempt_no=1,
        chapter_id="ch-1",
        answer="x",
        correct=None,
        feedback="f",
        at="2026-12-28T00:00:00+00:00",
    )
    assert AttemptRecord.from_dict(attempt.to_dict()) == attempt
    assert NOT_STARTED == "not_started" and COMPLETED == "completed"
