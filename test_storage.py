import json
import os

import pytest

from core.storage import StorageError, load_json, save_json


def test_missing_file_returns_default_not_error(tmp_path):
    r = load_json(str(tmp_path / "x.json"))
    assert r.ok and r.data == [] and not r.existed


def test_roundtrip_unicode(tmp_path):
    p = str(tmp_path / "p.json")
    save_json(p, [{"sym": "COMI", "name": "البنك"}])
    assert load_json(p).data[0]["name"] == "البنك"


def test_corrupt_file_not_overwritten_and_copied(tmp_path):
    p = tmp_path / "p.json"
    p.write_text("{not json", encoding="utf-8")
    r = load_json(str(p))
    assert not r.ok and r.data == []
    assert p.read_text(encoding="utf-8") == "{not json"          # الأصل لم يُلمس
    assert any(".corrupt-" in n for n in os.listdir(tmp_path))     # نسخة جانبية


def test_backup_created_before_overwrite(tmp_path):
    p = str(tmp_path / "p.json")
    save_json(p, [1])
    save_json(p, [2])
    bdir = tmp_path / "backups"
    baks = list(bdir.iterdir())
    assert len(baks) == 1 and json.loads(baks[0].read_text(encoding="utf-8")) == [1]
    assert load_json(p).data == [2]


def test_save_failure_raises_and_keeps_old_data(tmp_path):
    p = str(tmp_path / "p.json")
    save_json(p, [1])
    with pytest.raises(StorageError):
        save_json(p, [object()])                                    # غير قابل للتحويل لـ JSON
    assert load_json(p).data == [1]
    assert not [n for n in os.listdir(tmp_path) if ".tmp-" in n]


def test_refuses_none(tmp_path):
    with pytest.raises(StorageError):
        save_json(str(tmp_path / "p.json"), None)


def test_backup_rotation(tmp_path):
    p = str(tmp_path / "p.json")
    for i in range(30):
        save_json(p, [i])
    assert len(list((tmp_path / "backups").iterdir())) <= 20
