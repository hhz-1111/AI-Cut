"""安装包数字人封面合并：只补缺、不覆盖用户封面、删掉的不复活。"""

import json
from pathlib import Path

from server.infra.digital_human.cover_presets import merge_cover_presets


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _presets(tmp_path, version="v1") -> Path:
    presets = tmp_path / "assets" / "digital_human_covers"
    _write(presets / "avatars" / "a.jpg", b"cover-a")
    _write(presets / "avatars" / "b.jpg", b"cover-b")
    _write(presets / "covers.json", json.dumps(
        {"version": version, "covers": {"avatar-a": "a.jpg", "avatar-b": "b.jpg"}}
    ).encode())
    return presets


def test_补缺失的映射和图片(tmp_path):
    presets = _presets(tmp_path)
    root = tmp_path / "workspace" / "digital_human"

    added = merge_cover_presets(presets, root)

    assert added == 2
    assert (root / "avatars/a.jpg").read_bytes() == b"cover-a"
    covers = json.loads((root / "avatar_covers.json").read_text(encoding="utf-8"))
    assert covers == {"avatar-a": "a.jpg", "avatar-b": "b.jpg"}


def test_用户已有的封面不覆盖(tmp_path):
    presets = _presets(tmp_path)
    root = tmp_path / "workspace" / "digital_human"
    _write(root / "avatars/a.jpg", b"user-cover")
    _write(root / "avatar_covers.json",
           json.dumps({"avatar-a": "a.jpg"}).encode())

    added = merge_cover_presets(presets, root)

    assert added == 1
    assert (root / "avatars/a.jpg").read_bytes() == b"user-cover"
    covers = json.loads((root / "avatar_covers.json").read_text(encoding="utf-8"))
    assert covers == {"avatar-a": "a.jpg", "avatar-b": "b.jpg"}


def test_同一版本只合并一次_用户删掉不复活(tmp_path):
    presets = _presets(tmp_path)
    root = tmp_path / "workspace" / "digital_human"
    merge_cover_presets(presets, root)
    (root / "avatar_covers.json").unlink()

    assert merge_cover_presets(presets, root) == 0
    assert not (root / "avatar_covers.json").exists()

