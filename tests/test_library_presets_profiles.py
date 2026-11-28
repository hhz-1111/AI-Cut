"""预设画像要按运行时的缓存格式（{version, items}）合并，不能平铺。"""

import json
from pathlib import Path
from types import SimpleNamespace

from server.infra.library_presets import seed_presets
from server.infra.video import materials


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _config(tmp_path) -> SimpleNamespace:
    return SimpleNamespace(presets_dir=tmp_path / "presets",
                           library_dir=tmp_path / "library",
                           workspace_dir=tmp_path / "workspace")


def test_已有版本化画像时合并进_items(tmp_path):
    _write(tmp_path / "presets/library/普拉提/痛点/久坐.mp4", b"clip")
    digest = __import__("hashlib").sha256(b"clip").hexdigest()
    _write(tmp_path / "presets/manifest.json", json.dumps(
        {"version": "v1", "items": [{"path": "普拉提/痛点/久坐.mp4",
                                    "size": 4, "sha256": digest}]}).encode())
    _write(tmp_path / "presets/materials_profile.json",
           json.dumps({digest: {"summary": "预设画像"}}).encode())
    old_hash = "a" * 64
    # 运行时版本带"口径|模型|抽帧宽度"，用户文件版本必须跟当前口径一致才会合并
    version = materials.cache_version()
    _write(tmp_path / "workspace/materials_profile.json", json.dumps(
        {"version": version, "items": {old_hash: {"summary": "用户画像"}}}).encode())

    seed_presets(_config(tmp_path))

    profiles = json.loads((tmp_path / "workspace/materials_profile.json")
                          .read_text(encoding="utf-8"))
    assert profiles["version"] == version
    assert set(profiles["items"]) == {old_hash, digest}
