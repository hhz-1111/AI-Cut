"""素材库改名后的缓存失效 + 采纳前修正 + 修复脚本（无 ffmpeg/GPU 可跑）。"""

import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import repair_asset_refs as repair  # noqa: E402
from server.api import apply_materials  # noqa: E402
from server.api import create_app  # noqa: E402
from server.domain.render.assets import MediaDetails  # noqa: E402
from server.domain.video.project import ProjectCatalog  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media.library import FileLibraryFactory  # noqa: E402
from server.infra.project.files import FileProjectRepository  # noqa: E402
from server.infra.video import matching_cache, plan_cache  # noqa: E402


class FakeState:
    """只用到 library_factory 的假 state。"""

    def __init__(self, root: Path) -> None:
        self.library_factory = FileLibraryFactory(root)


def make_library(tmp_path: Path, files: list[tuple[str, str]]) -> Path:
    """在 tmp/library/<分类>/<文件名>.mp4 建空文件；files 是 (相对目录, 文件名)。"""
    root = tmp_path / "library"
    for folder, name in files:
        path = root / folder / f"{name}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    return root


def broll(asset_id: str) -> dict:
    return {"asset": {"asset_id": asset_id, "src_in_frame": 0}}


def test_布局指纹与顺序无关_不同库不同():
    first = plan_cache.layout_fingerprint(["b", "a", "a"])
    same = plan_cache.layout_fingerprint(["a", "b"])
    changed = plan_cache.layout_fingerprint(["a", "c"])

    assert first == same
    assert changed != first


def test_计划键带布局_同布局不变_换布局失效():
    def key(layout: str) -> str:
        return plan_cache.signature(
            source_hash="source", asset_id="a1", project="p", materials="m",
            pairs_file="", chooser_prompt="c", classifier_prompt="cl",
            scene_prompt="s", script_version="1", model="v", layout=layout)

    assert key("layout-a") != key("layout-b")


def test_配镜键带布局():
    def key(layout: str) -> str:
        return matching_cache._key("文案", [], 1, {}, "", "m", "1", layout)

    assert key("layout-a") != key("layout-b")


def test_最近方案带布局_库变了不命中(tmp_path):
    plan = {"project": "p", "segments": []}
    plan_cache.remember_last(tmp_path, "prj_a", plan, "layout-a")

    assert plan_cache.load_last(tmp_path, "prj_a", "layout-a") == plan
    assert plan_cache.load_last(tmp_path, "prj_a", "layout-b") is None


def test_旧快照没有布局指纹_按不命中处理(tmp_path):
    folder = tmp_path / "last_plans"
    folder.mkdir()
    target = folder / f"{plan_cache._project_key('prj_old')}.json"
    target.write_text(json.dumps({"project_id": "prj_old",
                                  "plan": {"project": "p"}}), encoding="utf-8")

    assert plan_cache.load_last(tmp_path, "prj_old", "layout-a") is None


def test_采纳时唯一同名自动修正(tmp_path):
    root = make_library(tmp_path, [("普拉提/素人体式", "动作1")])
    state = FakeState(root)
    rows = [broll("普拉提/素人动作/动作1")]

    warnings = apply_materials.repair_asset_refs(state, rows)

    assert rows[0]["asset"]["asset_id"] == "普拉提/素人体式/动作1"
    assert warnings and "动作1" in warnings[0]


def test_采纳时多候选_422且不改(tmp_path):
    root = make_library(tmp_path, [("普拉提/素人体式", "动作1"),
                                   ("普拉提/示例老师甲老师单人体式", "动作1")])
    state = FakeState(root)
    rows = [broll("普拉提/素人动作/动作1")]

    with pytest.raises(HTTPException) as exc:
        apply_materials.repair_asset_refs(state, rows)

    assert exc.value.status_code == 422
    assert "2 个同名文件" in exc.value.detail
    assert rows[0]["asset"]["asset_id"] == "普拉提/素人动作/动作1"


def test_采纳时无候选_422且不改(tmp_path):
    root = make_library(tmp_path, [("普拉提/素人体式", "别的")])
    state = FakeState(root)
    rows = [broll("普拉提/素人动作/动作1")]

    with pytest.raises(HTTPException) as exc:
        apply_materials.repair_asset_refs(state, rows)

    assert exc.value.status_code == 422
    assert "没有同名文件" in exc.value.detail
    assert rows[0]["asset"]["asset_id"] == "普拉提/素人动作/动作1"


def test_修过之后_旧文件名不再匹配_幂等(tmp_path):
    root = make_library(tmp_path, [("普拉提/素人体式", "动作1")])
    state = FakeState(root)
    rows = [broll("普拉提/素人动作/动作1")]

    apply_materials.repair_asset_refs(state, rows)
    again = apply_materials.repair_asset_refs(state, rows)

    assert again == []


def test_修复脚本_dry_run不写_apply备份且幂等(tmp_path):
    library = make_library(tmp_path, [("普拉提/素人体式", "动作1")])
    projects = tmp_path / "projects"
    project_dir = projects / "prj_test"
    project_dir.mkdir(parents=True)
    project = project_dir / "project.json"
    project.write_text(json.dumps({"timeline": {"brolls": [
        broll("普拉提/素人动作/动作1")]}}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    before = project.read_text(encoding="utf-8")
    out = tmp_path / "backup"

    dry = repair.run(projects, library, out, apply=False)
    assert dry["changes"] == 1 and dry["issues"] == 0
    assert project.read_text(encoding="utf-8") == before

    applied = repair.run(projects, library, out, apply=True)
    assert applied["changes"] == 1
    assert (out / "prj_test" / "project.json").is_file()
    fixed = json.loads(project.read_text(encoding="utf-8"))
    assert fixed["timeline"]["brolls"][0]["asset"]["asset_id"] == "普拉提/素人体式/动作1"

    again = repair.run(projects, library, out, apply=True)
    assert again["changes"] == 0


class FakeProbe:
    def details_of(self, path):
        return MediaDetails(width=720, height=1280, frame_count=300,
                            has_audio=False, has_video=True, fps="30")


def test_区间采纳接口_旧id自动修正后落盘(tmp_path):
    """真接口走一遍：旧分类 id 进 broll-intervals，落盘时已经是新 id，不再是 404 路径。"""
    make_library(tmp_path, [("普拉提/素人体式", "动作1")])
    catalog = ProjectCatalog.from_dict({"projects": [
        {"id": "普拉提", "teacher": "示例老师甲",
         "categories": {"素人体式": {"short": "素人体式"}}}]})
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output", projects=catalog)
    repository = FileProjectRepository(config.projects_dir)
    timeline = {"schema_version": "2.0", "project_id": "", "fps": "30",
                "duration_frames": 300, "canvas": {"w": 720, "h": 1280},
                "base": {"asset_id": "sample_v01"}, "brolls": [],
                "subtitles": {"enabled": False, "lines": []},
                "audio_tracks": [], "image_overlays": []}
    record = repository.create("旧引用", timeline)
    app = create_app(config, repository=repository)
    app.state.probe = FakeProbe()
    client = TestClient(app)

    response = client.post(
        f"/api/projects/{record.id}/broll-intervals",
        json={"version": record.version, "subtitles_mode": "keep", "intervals": [
            {"start_frame": 30, "end_frame": 60, "asset_id": "普拉提/素人动作/动作1",
             "category": "素人体式", "category_short": "素人体式", "origin": "ai"}]})

    assert response.status_code == 200, response.text
    saved = client.get(f"/api/projects/{record.id}").json()["timeline"]
    assert saved["brolls"][0]["asset"]["asset_id"] == "普拉提/素人体式/动作1"
