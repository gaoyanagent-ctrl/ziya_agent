"""单元测试：Argon2id 哈希适配器。"""

from __future__ import annotations

from atlas.adapters.hashing import Argon2PasswordHasher


def test_hash_verify_roundtrip() -> None:
    hasher = Argon2PasswordHasher()
    hashed = hasher.hash("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert hashed.startswith("$argon2id$")
    assert hasher.verify("correct horse battery staple", hashed)


def test_verify_wrong_password() -> None:
    hasher = Argon2PasswordHasher()
    hashed = hasher.hash("password-one")
    assert not hasher.verify("password-two", hashed)


def test_verify_malformed_hash_returns_false() -> None:
    hasher = Argon2PasswordHasher()
    assert not hasher.verify("anything", "not-a-valid-hash")
