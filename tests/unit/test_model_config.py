"""W16 单元测试：模型配置领域校验规则与用途清单。"""

from __future__ import annotations

import pytest

from atlas.domain.model_config import (
    DEFAULT_PURPOSES,
    ModelConfigError,
    validate_api_key_file,
    validate_base_url,
    validate_kind,
    validate_models,
    validate_notes,
    validate_price,
    validate_provider_id,
    validate_purpose,
    validate_quality,
)

pytestmark = pytest.mark.unit


class TestProviderId:
    def test_合法形态通过(self):
        assert validate_provider_id("spark") == "spark"
        assert validate_provider_id("my-provider_01") == "my-provider_01"

    def test_非法形态拒绝(self):
        for bad in ("", "  ", "-starts", "Upper", "has space", "a" * 65, "含中文"):
            with pytest.raises(ModelConfigError) as exc:
                validate_provider_id(bad)
            assert exc.value.code == "VALIDATION_ERROR"
            assert exc.value.status == 422


class TestBaseUrl:
    def test_http_https通过(self):
        assert (
            validate_base_url("https://myllmapi.naturedao.tech")
            == "https://myllmapi.naturedao.tech"
        )
        assert validate_base_url("http://localhost:8000/v1") == "http://localhost:8000/v1"

    def test_非绝对或非http拒绝(self):
        for bad in ("", "myllmapi.naturedao.tech", "ftp://host", "https://", "javascript:alert(1)"):
            with pytest.raises(ModelConfigError):
                validate_base_url(bad)


class TestModels:
    def test_去重与清洗(self):
        assert validate_models([" a ", "b", ""]) == ["a", "b"]

    def test_空列表与重复与超限拒绝(self):
        with pytest.raises(ModelConfigError):
            validate_models([])
        with pytest.raises(ModelConfigError):
            validate_models(["a", "a"])
        with pytest.raises(ModelConfigError):
            validate_models([f"m{i}" for i in range(33)])


class TestKindQuality:
    def test_kind枚举(self):
        assert validate_kind("private_net") == "private_net"
        assert validate_kind("cloud") == "cloud"
        with pytest.raises(ModelConfigError):
            validate_kind("public")

    def test_quality范围(self):
        assert validate_quality(8.0) == 8.0
        assert validate_quality("6") == 6.0
        for bad in (-0.1, 10.1, "abc", None):
            with pytest.raises(ModelConfigError):
                validate_quality(bad)


class TestApiKeyFile:
    def test_只验路径形态(self):
        assert validate_api_key_file("~/.codex/emerald.key") == "~/.codex/emerald.key"
        assert validate_api_key_file("") == ""
        with pytest.raises(ModelConfigError):
            validate_api_key_file("a\nb")
        with pytest.raises(ModelConfigError):
            validate_api_key_file("x" * 501)


class TestNotesAndPurpose:
    def test_notes长度(self):
        assert validate_notes("x" * 500) == "x" * 500
        with pytest.raises(ModelConfigError):
            validate_notes("x" * 501)

    def test_purpose规则(self):
        assert validate_purpose("chat") == "chat"
        for bad in ("", "Chat", "a b", "a" * 65):
            with pytest.raises(ModelConfigError):
                validate_purpose(bad)

    def test_默认用途清单(self):
        assert "chat" in DEFAULT_PURPOSES
        assert len(set(DEFAULT_PURPOSES)) == len(DEFAULT_PURPOSES)
        for purpose in DEFAULT_PURPOSES:
            assert validate_purpose(purpose) == purpose


class TestPrice:
    def test_合法价格(self):
        result = validate_price(
            {"input": 2.0, "output": 8.0, "currency": "CNY", "version": "2026-01"}
        )
        assert result["input"] == 2.0 and result["output"] == 8.0

    def test_非法价格(self):
        with pytest.raises(ModelConfigError):
            validate_price({"input": -1})
        with pytest.raises(ModelConfigError):
            validate_price({"input": "abc"})
        with pytest.raises(ModelConfigError):
            validate_price({"currency": ""})
