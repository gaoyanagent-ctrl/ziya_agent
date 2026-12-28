"""本地对象存储适配器单元测试（M10 / W10）。"""

from __future__ import annotations

import asyncio
import hashlib

import pytest

from atlas.adapters.storage import InvalidObjectKey, LocalObjectStore
from atlas.domain.artifact import new_object_key


@pytest.fixture()
def store(tmp_path):
    return LocalObjectStore(tmp_path / "volume")


def run(coro):
    return asyncio.run(coro)


class TestWriteFinalize:
    def test_roundtrip(self, store):
        data = b"hello artifacts"
        temp = run(store.write_temp(data))
        assert temp.sha256 == hashlib.sha256(data).hexdigest()
        assert temp.size == len(data)
        key = new_object_key()
        run(store.finalize(temp, key))
        assert run(store.read(key)) == data
        assert run(store.exists(key))

    def test_temp_file_not_in_root_listing(self, store):
        run(store.write_temp(b"x"))
        assert run(store.iter_entries()) == []
        assert len(run(store.iter_temp_entries())) == 1

    def test_finalize_twice_rejected(self, store):
        key = new_object_key()
        temp1 = run(store.write_temp(b"a"))
        run(store.finalize(temp1, key))
        temp2 = run(store.write_temp(b"b"))
        with pytest.raises(FileExistsError):
            run(store.finalize(temp2, key))

    def test_finalize_missing_temp(self, store):
        from atlas.ports.storage import TempObject

        bogus = TempObject(path="/nonexistent/x.bin", sha256="0" * 64, size=1)
        with pytest.raises(FileNotFoundError):
            run(store.finalize(bogus, new_object_key()))


class TestKeySafety:
    @pytest.mark.parametrize(
        "bad_key",
        ["../escape", "a/b", "", "A" * 32, "0" * 32 + "x"],
    )
    def test_invalid_key_rejected_on_write(self, store, bad_key):
        temp = run(store.write_temp(b"x"))
        with pytest.raises(InvalidObjectKey):
            run(store.finalize(temp, bad_key))

    def test_invalid_key_rejected_on_read(self, store):
        with pytest.raises(InvalidObjectKey):
            run(store.read("../../etc/passwd"))

    def test_read_missing_key(self, store):
        with pytest.raises(FileNotFoundError):
            run(store.read(new_object_key()))

    def test_delete_temp_name_validation(self, store):
        with pytest.raises(InvalidObjectKey):
            run(store.delete_temp("../evil.bin"))
        with pytest.raises(InvalidObjectKey):
            run(store.delete_temp("evil.txt"))


class TestReclaimSupport:
    def test_iter_entries_lists_final_files(self, store):
        keys = [new_object_key() for _ in range(3)]
        for key in keys:
            temp = run(store.write_temp(b"data"))
            run(store.finalize(temp, key))
        entries = run(store.iter_entries())
        assert {entry.key for entry in entries} == set(keys)
        assert all(entry.size == 4 for entry in entries)

    def test_delete_removes_file(self, store):
        key = new_object_key()
        temp = run(store.write_temp(b"x"))
        run(store.finalize(temp, key))
        run(store.delete(key))
        assert not run(store.exists(key))
