"""成果领域规则单元测试（M10 / W10）。"""

from __future__ import annotations

import pytest

from atlas.domain.artifact import (
    MAX_FILENAME_LENGTH,
    MAX_UPLOAD_BYTES,
    new_object_key,
    validate_filename,
    validate_object_key,
    validate_size,
)


class TestValidateFilename:
    def test_normal_name_passes(self):
        assert validate_filename("报告 v1.2.txt") == "报告 v1.2.txt"

    def test_strips_surrounding_whitespace(self):
        assert validate_filename("  notes.md  ") == "notes.md"

    @pytest.mark.parametrize("bad", ["", "   ", None])
    def test_empty_rejected(self, bad):
        with pytest.raises(ValueError):
            validate_filename(bad)

    def test_path_separator_rejected(self):
        with pytest.raises(ValueError):
            validate_filename("../../etc/passwd")
        with pytest.raises(ValueError):
            validate_filename("a/b.txt")
        with pytest.raises(ValueError):
            validate_filename("C:\\Windows\\system32")

    def test_dot_segments_rejected(self):
        with pytest.raises(ValueError):
            validate_filename("..")
        with pytest.raises(ValueError):
            validate_filename(".")
        with pytest.raises(ValueError):
            validate_filename("..hidden/../x")

    def test_control_chars_rejected(self):
        with pytest.raises(ValueError):
            validate_filename("file\x00name.txt")

    def test_too_long_rejected(self):
        with pytest.raises(ValueError):
            validate_filename("x" * (MAX_FILENAME_LENGTH + 1))


class TestValidateSize:
    def test_within_limit(self):
        validate_size(MAX_UPLOAD_BYTES)

    def test_over_limit_rejected(self):
        with pytest.raises(ValueError):
            validate_size(MAX_UPLOAD_BYTES + 1)

    def test_negative_rejected(self):
        with pytest.raises(ValueError):
            validate_size(-1)


class TestObjectKey:
    def test_new_key_format(self):
        key = new_object_key()
        assert validate_object_key(key)
        assert len(key) == 32

    def test_new_key_unique(self):
        assert new_object_key() != new_object_key()

    @pytest.mark.parametrize(
        "bad",
        ["", "../etc/passwd", "abc", "A" * 32, "0" * 31 + "g", "a" * 32 + "\n"],
    )
    def test_invalid_keys_rejected(self, bad):
        assert not validate_object_key(bad)
