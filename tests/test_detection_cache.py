"""检测结果缓存：内存 + 落盘、版本失效、空字幕不写缓存、警告透出。

落盘是为了重启不重跑检测；版本元数据是为了改了提示词/模型/切分算法后不再复用旧结果。
另外盯一条容易静默降级的坑：字幕一条都没读到时**不能**把空文案写进缓存，
否则以后每次都配不出东西，还看不出是哪一步坏的。
"""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

# sample() 就是"一条完整检测结果"，两份用例说的是同一件事，别各造一份
from test_detection_store import FPS, sample

from server.api import detection_cache, match_inputs, matching_pipeline
from server.api.detection_cache import (
    CACHE_DIRNAME,
    SPLIT_VERSION,
    get_detection,
    key_of,
    put_detection,
)
from server.domain.video.detector import KEEP_ON_FAILURE_SCENE
from server.domain.video.script import Caption
from server.infra.video import classify, vision
from server.infra.video.script_reader import load_scripts


def _config(**detection) -> SimpleNamespace:
    """只带检测配置的假 AppConfig（真 app 里是 AppConfig.detection）。"""
    return SimpleNamespace(detection=dict(detection))


def _unsteady() -> object:
    """一条带"模型没判稳"镜头的检测结果（P2 不能落盘）。"""
    return replace(sample(), scenes=("动作1", KEEP_ON_FAILURE_SCENE, "讲话1", "讲话2"),
                   warnings=("有 1 个镜头模型没判稳，已按保留处理（没有换）",))


def _state(library_dir: Path) -> SimpleNamespace:
    """最小 state：只有缓存 dict 和素材库目录（真实 app 里挂在 app.state 上）。"""
    return SimpleNamespace(detection_cache={},
                           config=SimpleNamespace(library_dir=Path(library_dir)))


class TestCacheFile:
    def test_重启后_同一_workspace_还能命中(self, tmp_path):
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)

        restarted = _state(tmp_path / "library")

        assert get_detection(restarted, "k1", FPS) == sample()

    def test_文件落在_detection_cache_目录_用_key_的哈希(self, tmp_path):
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)

        files = list((tmp_path / CACHE_DIRNAME).glob("*.json"))

        assert len(files) == 1
        assert len(files[0].stem) == 40        # sha256 前 40 位
        assert files[0].stem != "k1"           # 不直接拿 key 当文件名

    def test_元数据带_schema_和版本(self, tmp_path):
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)

        payload = json.loads(
            next((tmp_path / CACHE_DIRNAME).glob("*.json")).read_text(encoding="utf-8"))

        assert payload["schema"] == detection_cache.SCHEMA_VERSION
        assert payload["versions"] == {"split": SPLIT_VERSION,
                                       "classify": classify.PROMPT_VERSION,
                                       "model": vision.MODEL,
                                       "detection": ""}
        assert payload["detection"]["warnings"] == []

    def test_换了_fps_就命中不了(self, tmp_path):
        """key 里没有 fps，靠落盘结果里的 fps 字段发现帧号基准变了。"""
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)

        restarted = _state(tmp_path / "library")

        assert get_detection(restarted, "k1", 25.0) is None


class TestInvalidation:
    @pytest.mark.parametrize("target", ["split", "classify", "model"])
    def test_版本或模型变了就当未命中(self, tmp_path, monkeypatch, target):
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)
        restarted = _state(tmp_path / "library")

        changed = {"split": (detection_cache, "SPLIT_VERSION"),
                   "classify": (classify, "PROMPT_VERSION"),
                   "model": (vision, "MODEL")}[target]
        monkeypatch.setattr(changed[0], changed[1], "改过了")

        assert get_detection(restarted, "k1", FPS) is None

    def test_schema_不符当未命中(self, tmp_path):
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)
        target = next((tmp_path / CACHE_DIRNAME).glob("*.json"))
        payload = json.loads(target.read_text(encoding="utf-8"))
        payload["schema"] = "0"
        target.write_text(json.dumps(payload), encoding="utf-8")

        assert get_detection(_state(tmp_path / "library"), "k1", FPS) is None

    def test_JSON_坏了当未命中(self, tmp_path):
        put_detection(_state(tmp_path / "library"), "k1", sample(), FPS)
        target = next((tmp_path / CACHE_DIRNAME).glob("*.json"))
        target.write_text("{不是 JSON", encoding="utf-8")

        assert get_detection(_state(tmp_path / "library"), "k1", FPS) is None

    def test_目录不可写不炸_内存照常(self, tmp_path):
        blocked = tmp_path / "blocked"
        blocked.write_text("占位文件", encoding="utf-8")   # 让 mkdir 必定失败
        state = _state(blocked / "library")

        put_detection(state, "k1", sample(), FPS)

        assert get_detection(state, "k1", FPS) == sample()          # 内存还有
        assert get_detection(_state(blocked / "library"), "k1", FPS) is None

    def test_没有_config_只留内存(self):
        state = SimpleNamespace(detection_cache={})

        put_detection(state, "k1", sample(), FPS)

        assert get_detection(state, "k1", FPS) == sample()


class TestKey:
    def test_key_带切分版本(self, tmp_path):
        video = tmp_path / "v.mp4"
        video.write_bytes(b"video-a")

        assert key_of(str(video), 30).startswith(f"{SPLIT_VERSION}|")

    def test_路径不存在也带版本(self, tmp_path):
        """测试/虚拟路径走 missing 分支，同样要能按版本失效。"""
        key = key_of(str(tmp_path / "没有.mp4"), 30)

        assert key.startswith(f"{SPLIT_VERSION}|")
        assert "|missing|" in key

    def test_文件变了_key_就变(self, tmp_path):
        video = tmp_path / "v.mp4"
        video.write_bytes(b"video-a")
        before = key_of(str(video), 30)

        # 长度故意不同：Windows 上两次写可能落在同一个时间戳刻度里
        video.write_bytes(b"video-b-longer")

        assert key_of(str(video), 30) != before

    def test_帧数变了_key_就变(self, tmp_path):
        video = tmp_path / "v.mp4"
        video.write_bytes(b"video-a")

        assert key_of(str(video), 30) != key_of(str(video), 31)


def _script_state() -> SimpleNamespace:
    return SimpleNamespace(config=SimpleNamespace(vision_api_key="k"))


def _script_paths(tmp_path) -> dict:
    return {"scripts": tmp_path / "video_scripts.json"}


def _caption_reader(captions):
    return lambda *args, **kwargs: captions


class TestEmptyCaptions:
    """空字幕不写缓存：一次模型空回不能变成"这条片子永远没文案"。"""

    def test_全空字幕_抛中文错且不写缓存(self, tmp_path, monkeypatch):
        monkeypatch.setattr(match_inputs, "read_captions",
                            _caption_reader([Caption(0, 30, ""), Caption(30, 60, "  ")]))
        paths = _script_paths(tmp_path)

        with pytest.raises(matching_pipeline.MatchError, match="没读到画面字幕"):
            matching_pipeline._script_of(_script_state(), "ast_1", "/v.mp4",
                                         0, 60, paths, "digest")

        assert not paths["scripts"].exists()

    def test_没读到之后重试还能重新读(self, tmp_path, monkeypatch):
        """上一次空回没有写缓存，所以下一次不会被空文案挡住。"""
        paths = _script_paths(tmp_path)
        monkeypatch.setattr(match_inputs, "read_captions",
                            _caption_reader([Caption(0, 30, "")]))
        with pytest.raises(matching_pipeline.MatchError):
            matching_pipeline._script_of(_script_state(), "ast_1", "/v.mp4",
                                         0, 60, paths, "digest")

        monkeypatch.setattr(match_inputs, "read_captions",
                            _caption_reader([Caption(0, 30, "今天价格")]))
        script = matching_pipeline._script_of(_script_state(), "ast_1", "/v.mp4",
                                              0, 60, paths, "digest")

        assert script.captions[0].text == "今天价格"
        assert "ast_1@digest" in load_scripts(paths["scripts"])

    def test_缓存里已有的空文案也当没缓存(self, tmp_path, monkeypatch):
        """修复前写进去的空文案是毒缓存：不能让它挡住重读。"""
        from server.domain.video.script import VideoScript
        from server.infra.video.script_reader import save_scripts

        paths = _script_paths(tmp_path)
        save_scripts(paths["scripts"], {"ast_1@digest": VideoScript(
            asset_id="ast_1", captions=(Caption(0, 60, ""),))})
        monkeypatch.setattr(match_inputs, "read_captions",
                            _caption_reader([Caption(0, 60, "今天价格")]))

        script = matching_pipeline._script_of(_script_state(), "ast_1", "/v.mp4",
                                              0, 60, paths, "digest")

        assert script.captions[0].text == "今天价格"

    def test_毒缓存重读还是空_报错且不改原文件(self, tmp_path, monkeypatch):
        from server.domain.video.script import VideoScript
        from server.infra.video.script_reader import save_scripts

        paths = _script_paths(tmp_path)
        save_scripts(paths["scripts"], {"ast_1@digest": VideoScript(
            asset_id="ast_1", captions=(Caption(0, 60, ""),))})
        before = paths["scripts"].read_text(encoding="utf-8")
        monkeypatch.setattr(match_inputs, "read_captions",
                            _caption_reader([Caption(0, 60, "")]))

        with pytest.raises(matching_pipeline.MatchError, match="没读到画面字幕"):
            matching_pipeline._script_of(_script_state(), "ast_1", "/v.mp4",
                                         0, 60, paths, "digest")

        assert paths["scripts"].read_text(encoding="utf-8") == before


class TestWarnings:
    """检测阶段的警告要一路透到用户面前：服务端日志里说等于没说。"""

    def test_计划合并检测警告_不覆盖自己的(self):
        plan = {"segments": [], "warnings": ["计划自己的提醒"]}

        matching_pipeline._add_detection_warnings(plan, sample(warnings=("检测的提醒",)))

        assert plan["warnings"] == ["计划自己的提醒", "检测的提醒"]

    def test_没有检测警告就不动计划(self):
        plan = {"warnings": ["计划自己的提醒"]}

        matching_pipeline._add_detection_warnings(plan, sample())

        assert plan["warnings"] == ["计划自己的提醒"]


class TestUnsteady:
    """P2：模型没判稳的检测结果不能固化进缓存，否则重新分析永远不重问那几个镜头。"""

    def test_没判稳就不落盘(self, tmp_path):
        state = _state(tmp_path / "library")

        put_detection(state, "k1", _unsteady(), FPS)

        assert list((tmp_path / CACHE_DIRNAME).glob("*.json")) == []
        assert get_detection(state, "k1", FPS) is None

    def test_命中旧的没判稳缓存也当未命中(self, tmp_path):
        """修复前写进去的缓存：读回来不认、重算；重算成功后正常覆盖。"""
        detection_cache._save(tmp_path, "k1", _unsteady(), FPS)
        restarted = _state(tmp_path / "library")

        assert get_detection(restarted, "k1", FPS) is None
        assert "k1" not in restarted.detection_cache

        put_detection(restarted, "k1", sample(), FPS)

        assert get_detection(restarted, "k1", FPS) == sample()

    def test_正常结果照常落盘(self, tmp_path):
        state = _state(tmp_path / "library")
        put_detection(state, "k1", sample(), FPS)

        assert get_detection(_state(tmp_path / "library"), "k1", FPS) == sample()


class TestConfigFingerprint:
    """P1：检测缓存要跟着 config/app.json 的 detection 段失效（改阈值后必须重算）。"""

    def test_配置进版本指纹(self):
        first = detection_cache.versions(_config(high=0.65, low=0.35))
        second = detection_cache.versions(_config(high=0.8, low=0.35))

        assert first["detection"]
        assert first["detection"] != second["detection"]
        assert detection_cache.versions()["detection"] == ""

    def test_改了配置_key_就变(self, tmp_path):
        video = tmp_path / "v.mp4"
        video.write_bytes(b"video-a")

        before = key_of(str(video), 30, _config(high=0.65))
        after = key_of(str(video), 30, _config(high=0.8))

        assert before.startswith(f"{SPLIT_VERSION}|")
        assert before != after

    def test_改配置后旧缓存命中不了(self, tmp_path):
        state = _state(tmp_path / "library")
        put_detection(state, "k1", sample(), FPS, _config(high=0.65))

        same = get_detection(_state(tmp_path / "library"), "k1", FPS,
                             _config(high=0.65))
        changed = get_detection(_state(tmp_path / "library"), "k1", FPS,
                                _config(high=0.8))

        assert same == sample()
        assert changed is None
