"""JSON 原子读写：坏文件回默认值、写失败不留 .tmp、编码/缩进不变。"""

import json

import pytest

from server.infra.project.json_io import read_json, read_json_or, write_json_atomic


def test_read_json_or_缺文件和坏文件都回默认值(tmp_path):
    assert read_json_or(tmp_path / "none.json", {}) == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{不是 JSON", encoding="utf-8")
    assert read_json_or(bad, []) == []
    assert read_json_or(bad, None) is None


def test_read_json_缺文件抛_坏文件抛_正常能读(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_json(tmp_path / "none.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        read_json(bad)
    good = tmp_path / "good.json"
    good.write_text('{"a": 1}', encoding="utf-8")
    assert read_json(good) == {"a": 1}


def test_写_utf8中文不转义_默认缩进2_无tmp残留(tmp_path):
    target = tmp_path / "sub" / "data.json"
    write_json_atomic(target, {"名字": "第1句"})
    assert not (target.parent / (target.name + ".tmp")).exists()
    assert target.read_text(encoding="utf-8") == '{\n  "名字": "第1句"\n}'


def test_写_indent为None_单行(tmp_path):
    target = tmp_path / "data.json"
    write_json_atomic(target, {"a": [1, 2]}, indent=None)
    assert target.read_text(encoding="utf-8") == '{"a": [1, 2]}'


def test_写_不可序列化对象走default(tmp_path):
    class Custom:
        pass

    target = tmp_path / "data.json"
    write_json_atomic(target, {"obj": Custom()}, default=str)
    assert json.loads(target.read_text(encoding="utf-8"))["obj"]


def test_替换覆盖旧文件(tmp_path):
    target = tmp_path / "data.json"
    write_json_atomic(target, {"v": 1})
    write_json_atomic(target, {"v": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 2}
