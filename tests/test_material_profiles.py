"""素材画像：缓存复用与作废、同内容只问一次、从模型回答拼画像。

只测不花钱、不碰 ffmpeg 的部分是纯逻辑；真调模型和真抽帧由
scripts/profile_materials.py 跑一遍看结果 —— 那是给人看的，不是断言。

缓存那块必须有测试：它失效的方式是"悄悄又烧一遍钱"，屏幕上什么都看不出来。
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from golden import clip_factory as clips
from server.infra.media import LibraryEntry
from server.infra.video import materials, vision
from server.infra.video.materials import (
    PROFILE_VERSION,
    content_hash,
    load_cache,
    profile_library,
    save_cache,
)

VISUAL = {
    "summary": "一位女士在瑜伽垫上演示抬腿",
    "tags": ["健身动作", "瑜伽垫"],
    "on_screen_text": "",
    "intents": ["动作教学"],
    "frames": 88,
    "fps": "30",
    "width": 720,
    "height": 1280,
}


def _entry(asset_id: str, path: Path, project: str = "普拉提",
           category: str = "示例老师甲老师单人体式") -> LibraryEntry:
    return LibraryEntry(asset_id=asset_id, path=path, filename=path.name,
                        project=project, category=category)


def test_缓存写进去再读回来一模一样(tmp_path):
    saved = {"a" * 64: dict(VISUAL), "b" * 64: {**VISUAL, "summary": "别的画面"}}
    cache = tmp_path / "profiles.json"

    save_cache(cache, saved)
    assert load_cache(cache) == saved


def test_版本对不上老缓存自动作废(tmp_path):
    """提示词改了、抽帧方式改了，老描述就不能再用 —— 否则配镜会拿着过期的画像选素材。"""
    cache = tmp_path / "profiles.json"
    save_cache(cache, {"a" * 64: dict(VISUAL)})

    raw = json.loads(cache.read_text(encoding="utf-8"))
    raw["version"] = "0"
    cache.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    assert load_cache(cache) == {}
    assert PROFILE_VERSION != "0"


def test_没有缓存文件就是空的(tmp_path):
    assert load_cache(tmp_path / "根本没有.json") == {}


def test_内容相同的两个文件哈希一样(tmp_path):
    """同一段素材复制到两个项目里，画像要能认出来只问一次模型。"""
    first, second = tmp_path / "普拉提" / "a.mp4", tmp_path / "瑜伽" / "a.mp4"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_bytes(b"same-content")
    second.write_bytes(b"same-content")

    assert content_hash(first) == content_hash(second)


@pytest.mark.render
def test_缓存命中就不再问模型(tmp_path, encoder):
    library = tmp_path / "library"
    clips.make_solid(library / "ast_mat_1.mp4", "00CCFF", 60, encoder)
    cache = tmp_path / "profiles.json"
    calls: list[str] = []

    def fake_reader(path, info, prompt):
        calls.append(path.name)
        return dict(VISUAL)

    entries = [_entry("ast_mat_1", library / "ast_mat_1.mp4")]
    first = profile_library(entries, cache, reader=fake_reader)
    assert first.asked == 1
    assert list(first.profiles) == ["ast_mat_1"]

    second = profile_library(entries, cache, reader=fake_reader)
    assert second.asked == 0, "缓存命中了却又去问模型 —— 这是重复烧钱"
    assert calls == ["ast_mat_1.mp4"]

    forced = profile_library(entries, cache, reader=fake_reader, force=True)
    assert forced.asked == 1
    assert calls == ["ast_mat_1.mp4", "ast_mat_1.mp4"]


@pytest.mark.render
def test_同内容只问一次_两个项目各拿一份画像(tmp_path, encoder):
    library = tmp_path / "library"
    clips.make_solid(library / "x.mp4", "00CCFF", 60, encoder)
    cache = tmp_path / "profiles.json"
    calls: list[str] = []

    def fake_reader(path, info, prompt):
        calls.append(path.name)
        return dict(VISUAL)

    entries = [_entry("普拉提/示例老师甲老师动作/x", library / "x.mp4"),
               _entry("瑜伽/示例老师乙老师动作/x", library / "x.mp4", project="瑜伽",
                      category="示例老师乙老师单人体式")]
    run = profile_library(entries, cache, reader=fake_reader)

    assert calls == ["x.mp4"], "同一段内容问了两遍，白花钱"
    assert set(run.profiles) == {"普拉提/示例老师甲老师动作/x", "瑜伽/示例老师乙老师动作/x"}
    assert run.profiles["瑜伽/示例老师乙老师动作/x"].project == "瑜伽"


@pytest.mark.render
def test_缓存里排在后面的条目不会被漏掉(tmp_path, encoder):
    """回归：一条一存只覆盖到"最后一个新问的"，缓存命中又排在它后面的会被悄悄丢掉。

    真的丢过一条（sample_v09），而且不报错 —— 下一轮配镜就少一个候选素材。
    """
    library = tmp_path / "library"
    clips.make_solid(library / "a.mp4", "00CCFF", 60, encoder)
    clips.make_solid(library / "z.mp4", "FF8800", 60, encoder)
    cache = tmp_path / "profiles.json"
    # z 已经问过了（排在 a 后面，正是会被漏掉的位置）
    save_cache(cache, {content_hash(library / "z.mp4"): dict(VISUAL)})

    def fake_reader(path, info, prompt):
        return {**VISUAL, "summary": f"{path.stem} 的画面"}

    entries = [_entry("a", library / "a.mp4"), _entry("z", library / "z.mp4")]
    run = profile_library(entries, cache, reader=fake_reader)

    assert run.asked == 1, "z 已经缓存过了，不该再问"
    assert set(run.profiles) == {"a", "z"}


@pytest.fixture(autouse=True)
def _reset_provider(monkeypatch):
    monkeypatch.delenv("MIMO_FRAME_WIDTH", raising=False)
    yield
    vision.reset_provider()


class TestProfileWidth:
    """素材画像的抽帧宽度跟着 provider 走：qwen 压帧省钱，mimo 保留原口径。"""

    def test_qwen_走压帧口径(self):
        vision.configure_provider("qwen", "sk-qwen")

        assert materials.frame_width() == 360

    def test_mimo_保留原口径(self):
        vision.configure_provider("mimo", "sk-mimo")

        assert materials.frame_width() == 480

    def test_未装配时回老默认(self):
        assert materials.frame_width() == 480

    def test_环境变量覆盖(self, monkeypatch):
        monkeypatch.setenv("MIMO_FRAME_WIDTH", "240")
        vision.configure_provider("qwen", "sk-qwen")

        assert materials.frame_width() == 240

    def test_画像抽帧按当前宽度(self, monkeypatch):
        seen: list[int] = []
        monkeypatch.setattr(materials, "extract_frame",
                            lambda path, frame, width=0: seen.append(width) or b"frame")
        monkeypatch.setattr(materials, "ask_json", lambda *args, **kwargs: None)
        vision.configure_provider("qwen", "sk-qwen")

        materials.mimo_reader("sk-qwen")(
            Path("a.mp4"), SimpleNamespace(frame_count=30), "提示词")

        assert seen == [360, 360, 360]

    def test_缓存版本带模型和宽度(self):
        vision.configure_provider("qwen", "sk-qwen")
        qwen_version = materials.cache_version()
        vision.configure_provider("mimo", "sk-mimo")
        mimo_version = materials.cache_version()

        assert "qwen3.8-flash" in qwen_version and qwen_version.endswith("|360")
        assert mimo_version != qwen_version and mimo_version.endswith("|480")

    def test_环境变量改宽度也会换缓存版本(self, monkeypatch):
        vision.configure_provider("qwen", "sk-qwen")
        before = materials.cache_version()

        monkeypatch.setenv("MIMO_FRAME_WIDTH", "240")

        assert materials.cache_version() != before
        assert materials.cache_version().endswith("|240")

    def test_换_provider_后旧画像不复用(self, tmp_path):
        cache = tmp_path / "profiles.json"
        vision.configure_provider("qwen", "sk-qwen")
        materials.save_cache(cache, {"a" * 64: dict(VISUAL)})

        vision.configure_provider("mimo", "sk-mimo")

        assert materials.load_cache(cache) == {}

    def test_换_provider_后重新问模型(self, tmp_path, monkeypatch):
        library = tmp_path / "library"
        library.mkdir()
        (library / "a.mp4").write_bytes(b"clip")
        cache = tmp_path / "profiles.json"
        calls: list[str] = []

        def fake_visual(path, read, prompt):
            calls.append(str(path))
            return dict(VISUAL)

        monkeypatch.setattr(materials, "_visual_for", fake_visual)
        entries = [_entry("a", library / "a.mp4")]

        vision.configure_provider("qwen", "sk-qwen")
        first = materials.profile_library(entries, cache, reader=lambda *args: None)
        vision.configure_provider("mimo", "sk-mimo")
        second = materials.profile_library(entries, cache, reader=lambda *args: None)

        assert first.asked == 1 and second.asked == 1
        assert len(calls) == 2, "换 provider 后旧画像不该复用"
