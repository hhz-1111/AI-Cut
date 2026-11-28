"""安装包空镜预设的播种：只补缺、不重复、不覆盖、删掉的不复活。"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from server.infra.library_presets import seed_presets
from server.infra.video import materials


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _config(tmp_path) -> SimpleNamespace:
    return SimpleNamespace(presets_dir=tmp_path / "presets",
                           library_dir=tmp_path / "library",
                           workspace_dir=tmp_path / "workspace")


def _make_presets(tmp_path, files: dict[str, bytes]) -> None:
    presets = tmp_path / "presets"
    items = []
    for rel, data in files.items():
        _write(presets / "library" / rel, data)
        items.append({"path": rel, "size": len(data),
                      "sha256": hashlib.sha256(data).hexdigest()})
    _write(presets / "manifest.json",
           json.dumps({"version": "v1", "items": items}).encode())
    profiles = {hashlib.sha256(data).hexdigest(): {"summary": f"画像{rel}"}
                for rel, data in files.items()}
    _write(presets / "materials_profile.json",
           json.dumps(profiles, ensure_ascii=False).encode())


def test_缺的才补_画像一起补_第二次不重复(tmp_path):
    _make_presets(tmp_path, {"普拉提/痛点/久坐.mp4": b"clip-a"})
    config = _config(tmp_path)

    first = seed_presets(config)
    second = seed_presets(config)

    assert first["added"] == 1
    assert second["added"] == 0
    assert (tmp_path / "library/普拉提/痛点/久坐.mp4").read_bytes() == b"clip-a"
    profiles = json.loads((tmp_path / "workspace/materials_profile.json").read_text(encoding="utf-8"))
    assert profiles["version"] == materials.cache_version()   # 版本带口径|模型|抽帧宽度
    assert len(profiles["items"]) == 1


def test_本项目已有同内容就不补(tmp_path):
    _make_presets(tmp_path, {"普拉提/痛点/久坐.mp4": b"same"})
    _write(tmp_path / "library/普拉提/痛点/同事传的.mp4", b"same")

    counts = seed_presets(_config(tmp_path))

    assert counts["added"] == 0
    assert counts["duplicates"] == 1
    assert not (tmp_path / "library/普拉提/痛点/久坐.mp4").exists()


def test_同名不同内容不覆盖_补成_2(tmp_path):
    _make_presets(tmp_path, {"普拉提/痛点/久坐.mp4": b"preset"})
    original = _write(tmp_path / "library/普拉提/痛点/久坐.mp4", b"user")

    seed_presets(_config(tmp_path))

    assert original.read_bytes() == b"user"
    assert (tmp_path / "library/普拉提/痛点/久坐 (2).mp4").read_bytes() == b"preset"


def test_跨项目同内容仍然补(tmp_path):
    _make_presets(tmp_path, {"普拉提/痛点/久坐.mp4": b"same"})
    _write(tmp_path / "library/瑜伽/痛点/久坐.mp4", b"same")

    counts = seed_presets(_config(tmp_path))

    assert counts["added"] == 1
    assert (tmp_path / "library/普拉提/痛点/久坐.mp4").is_file()


def test_用户删掉的预设不会被复活(tmp_path):
    _make_presets(tmp_path, {"普拉提/痛点/久坐.mp4": b"clip"})
    config = _config(tmp_path)
    seed_presets(config)
    (tmp_path / "library/普拉提/痛点/久坐.mp4").unlink()

    seed_presets(config)

    assert not (tmp_path / "library/普拉提/痛点/久坐.mp4").exists()

