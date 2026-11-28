"""后台预热字幕样式缓存：同一份缓存键、不写工程、失败静默。

验收重点：预热完用户进编辑器时 apply 不再量样式（不用 monkeypatch 计次就证明不了），
以及"预热失败/工程不在/数字人工程"都不该冒任何错。
"""

from types import SimpleNamespace

import pytest

from server.api import apply_subtitles, style_warm
from server.domain.project import ProjectNotFound
from server.domain.timeline import Timeline
from server.infra.subtitle import style_measure
from test_apply_subtitles_style import (
    fake_measurer,
    measurement,
    patch_scripts,
    sample,
    script_with,
    timeline_dict,
)

#: 真实的默认延迟（autouse fixture 会把它改小，测试不用干等 2.5 秒）。
DELAY_AT_IMPORT = style_warm.WARM_DELAY_SEC

SCRIPT = ((30, 45, "第一句"), (45, 60, "第二句"), (60, 75, "第三句"))
BROLLS = [{"start_frame": 30, "end_frame": 75}]
PLAN = {"segments": [{"start_frame": 30, "end_frame": 75,
                      "pieces": [{"asset_id": "m1", "start_frame": 30,
                                  "end_frame": 75, "src_in_frame": 0}]}]}


@pytest.fixture(autouse=True)
def fast_delay(monkeypatch):
    monkeypatch.setattr(style_warm, "WARM_DELAY_SEC", 0.01)


class FakeLibrary:
    def __init__(self, path) -> None:
        self.path = path

    def path_of(self, asset_id: str):
        return self.path


class FakeRepository:
    """只读工程：写操作记下来，用来断言"预热一个字节都没写"。"""

    def __init__(self, timeline=None, error=None) -> None:
        self.timeline = timeline
        self.error = error
        self.writes: list[tuple] = []

    def get(self, project_id: str):
        if self.error is not None:
            raise self.error
        return SimpleNamespace(id=project_id, version=1, timeline=self.timeline)

    def save_timeline(self, *args, **kwargs):
        self.writes.append(args)
        raise AssertionError("预热不该写工程")


def state_of(tmp_path, repository, measurer=None):
    source = tmp_path / "source.mp4"
    if not source.exists():
        source.write_bytes(b"fake-video")
    return SimpleNamespace(
        config=SimpleNamespace(style_probe={}, fonts_dir=None,
                               workspace_dir=tmp_path),
        library_factory=lambda ids: FakeLibrary(source),
        style_measurer=measurer,
        repository=repository,
    )


def timeline_data(**kw) -> dict:
    meta = kw.pop("meta", None)
    data = timeline_dict(**kw)
    data["meta"] = meta or {}
    return data


def scene(tmp_path, monkeypatch, measurer, **timeline_kw):
    """常见现场：方案刚落盘，工程时间轴还是空的（没有 style）。"""
    patch_scripts(monkeypatch, tmp_path / "video_scripts.json", script_with(*SCRIPT))
    repository = FakeRepository(timeline_data(**timeline_kw))
    return state_of(tmp_path, repository, measurer), repository


def run_warm(state, plan=PLAN, project_id="prj_1"):
    timer = style_warm.start_warm(state, project_id, plan)
    if timer is not None:
        timer.join(5)
    return timer


def apply_once(state, brolls=BROLLS):
    timeline = Timeline.from_dict(timeline_data())
    return apply_subtitles.subtitles_for(state, timeline, brolls, "regenerate")


class TestWarmFillsSameCache:
    def test_预热后_apply_不再量样式(self, tmp_path, monkeypatch):
        calls = []
        measurer = fake_measurer(measurement(
            sample("第一句", 30, 45), sample("第二句", 45, 60),
            sample("第三句", 60, 75)), calls=calls)
        state, repository = scene(tmp_path, monkeypatch, measurer)

        run_warm(state)

        assert len(calls) == 1, "预热该量一次"
        subtitles, _warning = apply_once(state)
        assert len(calls) == 1, "预热后 apply 不该再量"
        assert subtitles["style_source"]["kind"] == "measured"
        assert repository.writes == []

    def test_预热写的是同一份落盘缓存_换进程也能命中(self, tmp_path, monkeypatch):
        measurer = fake_measurer(measurement(
            sample("第一句", 30, 45), sample("第二句", 45, 60),
            sample("第三句", 60, 75)))
        state, _repository = scene(tmp_path, monkeypatch, measurer)
        run_warm(state)

        calls = []
        restarted = state_of(
            tmp_path, FakeRepository(timeline_data()),
            fake_measurer(measurement(sample("第一句", 30, 45)), calls=calls))
        subtitles, _warning = apply_once(restarted)

        assert calls == [], "落盘缓存该被 apply 命中"
        assert subtitles["style_source"]["kind"] == "measured"

    def test_缓存键与_apply_选中的样本一致(self, tmp_path, monkeypatch):
        """同一 plan：预热量到的样本文字 == apply 要量的样本文字。"""
        seen = []

        def measurer(path, samples, *, fonts_dir=None, options=None):
            seen.append([item["text"] for item in samples])
            return measurement(sample("第一句", 30, 45))

        state, _repository = scene(tmp_path, monkeypatch, measurer)

        run_warm(state)
        apply_once(state)

        assert len(seen) == 1

    def test_已经量过样式的工程不再预热(self, tmp_path, monkeypatch):
        def should_not_run(path, samples, *, fonts_dir=None, options=None):
            raise AssertionError("measured 样式不该再量")

        style = {"font": "特黑体", "size_pct": 4.5, "color": "#FFD400"}
        state, _repository = scene(tmp_path, monkeypatch, should_not_run,
                                   style=style, style_source={"kind": "measured"})

        assert apply_subtitles.warm_style(
            state, Timeline.from_dict(timeline_data(style=style,
                                                    style_source={"kind": "measured"})),
            BROLLS) is False

    def test_手动样式不预热(self, tmp_path, monkeypatch):
        def should_not_run(path, samples, *, fonts_dir=None, options=None):
            raise AssertionError("manual 样式不该量")

        state, _repository = scene(tmp_path, monkeypatch, should_not_run)
        timeline = Timeline.from_dict(timeline_data(
            style={"font": "特黑体"}, style_source={"kind": "manual"}))

        assert apply_subtitles.warm_style(state, timeline, BROLLS) is False

    def test_数字人工程不预热(self, tmp_path, monkeypatch):
        def should_not_run(path, samples, *, fonts_dir=None, options=None):
            raise AssertionError("数字人工程不量原片样式")

        state, _repository = scene(tmp_path, monkeypatch, should_not_run)
        timeline = Timeline.from_dict(timeline_data(meta={"digital_task_id": "t1"}))

        assert apply_subtitles.warm_style(state, timeline, BROLLS) is False


class TestBackgroundThread:
    def test_不阻塞调用方_到点才在后台量(self, tmp_path, monkeypatch):
        monkeypatch.setattr(style_warm, "WARM_DELAY_SEC", 0.2)
        calls = []
        state, _repository = scene(
            tmp_path, monkeypatch,
            fake_measurer(measurement(sample("第一句", 30, 45)), calls=calls))

        timer = style_warm.start_warm(state, "prj_1", PLAN)

        assert timer is not None and timer.daemon is True
        assert timer.name == "style-warm"
        assert calls == [], "start_warm 该立刻返回，量测在延迟之后"
        timer.join(5)
        assert len(calls) == 1

    def test_默认延迟是_2到3_秒(self):
        assert 2.0 <= DELAY_AT_IMPORT <= 3.0

    def test_方案没有段就不起线程(self, tmp_path, monkeypatch):
        state, _repository = scene(
            tmp_path, monkeypatch, fake_measurer(measurement()))

        assert style_warm.start_warm(state, "prj_1", {"segments": []}) is None
        assert style_warm.start_warm(state, "", PLAN) is None
        assert style_warm.start_warm(state, "prj_1", None) is None


    def test_起不了线程就当没预热(self, tmp_path, monkeypatch):
        def no_thread(*args, **kwargs):
            raise RuntimeError("can't start new thread")

        state, _repository = scene(
            tmp_path, monkeypatch, fake_measurer(measurement()))
        monkeypatch.setattr(style_warm.threading, "Timer", no_thread)

        assert style_warm.start_warm(state, "prj_1", PLAN) is None


class TestSilentFailures:
    def test_量测失败静默_不影响分析(self, tmp_path, monkeypatch):
        def boom(path, samples, *, fonts_dir=None, options=None):
            raise style_measure.MeasureError("量不了")

        state, repository = scene(tmp_path, monkeypatch, boom)
        timer = run_warm(state)

        assert timer is not None and not timer.is_alive()
        assert repository.writes == []

    def test_工程不在了静默(self, tmp_path, monkeypatch):
        calls = []
        measurer = fake_measurer(measurement(), calls=calls)
        state = state_of(tmp_path, FakeRepository(error=ProjectNotFound("没有这个工程")),
                         measurer)

        run_warm(state)

        assert calls == []

    def test_读工程炸了也静默(self, tmp_path, monkeypatch):
        state = state_of(tmp_path, FakeRepository(error=RuntimeError("磁盘炸了")),
                         fake_measurer(measurement()))

        run_warm(state)

    def test_方案形状对不上静默(self, tmp_path, monkeypatch):
        calls = []
        state, repository = scene(
            tmp_path, monkeypatch, fake_measurer(measurement(), calls=calls))

        timer = run_warm(state, {"segments": [{"start_frame": 30, "end_frame": 75,
                                              "pieces": []}]})

        assert timer is not None and not timer.is_alive()
        assert repository.writes == []


def pipeline_state(tmp_path):
    library = tmp_path / "library"
    library.mkdir(exist_ok=True)
    return SimpleNamespace(config=SimpleNamespace(workspace_dir=tmp_path,
                                                  library_dir=library))


def stub_pipeline(monkeypatch, recorder, cached=None):
    """把 run_match 的外部依赖全换掉，只留"落盘/命中 → 预热"这条接线。"""
    from server.api import matching_pipeline

    ctx = {"asset_id": "a", "paths": {"reuse": ""}, "digest": "",
           "history": {}, "profiles": {}, "workspace": ""}
    monkeypatch.setattr(matching_pipeline, "start_warm",
                        lambda state, pid, plan: recorder.append(plan))
    monkeypatch.setattr(matching_pipeline, "_require_materials",
                        lambda state: SimpleNamespace(keys=lambda: []))
    monkeypatch.setattr(matching_pipeline, "_start", lambda state, pid: dict(ctx))
    monkeypatch.setattr(matching_pipeline, "_detect_and_script",
                        lambda state, c, progress, trace: (None, None))
    monkeypatch.setattr(matching_pipeline, "_project_of",
                        lambda *args, **kwargs: SimpleNamespace(id="p"))
    monkeypatch.setattr(matching_pipeline, "_profiles_of", lambda state: {})
    monkeypatch.setattr(matching_pipeline, "_plan_key", lambda *args, **kwargs: "k")
    monkeypatch.setattr(matching_pipeline, "_use_cached_plan",
                        lambda *args, **kwargs: cached)
    monkeypatch.setattr(matching_pipeline, "_compute",
                        lambda *args, **kwargs: {"segments": list(PLAN["segments"])})
    monkeypatch.setattr(matching_pipeline, "save_plan", lambda *args, **kwargs: None)
    monkeypatch.setattr(matching_pipeline, "remember_last", lambda *args, **kwargs: None)
    monkeypatch.setattr(matching_pipeline, "_record_manifest",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr(matching_pipeline.reuse, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(matching_pipeline.reuse, "save_history",
                        lambda *args, **kwargs: None)
    monkeypatch.setenv("CUT_ANALYSIS_METRICS", "0")
    return matching_pipeline


class TestPipelineHook:
    def test_方案落盘后起一次预热_与分析结果是同一份(self, tmp_path, monkeypatch):
        recorder = []
        pipeline = stub_pipeline(monkeypatch, recorder)

        plan = pipeline.run_match(pipeline_state(tmp_path), "prj_1",
                                  lambda *args: None)

        assert recorder == [plan], "落盘后要拿刚生成的 plan 预热"
        assert plan["cached"] is False
        assert "timings" in plan, "job 返回的方案字段照旧"

    def test_计划缓存命中也预热_返回缓存方案(self, tmp_path, monkeypatch):
        cached = {"segments": [{"start_frame": 0, "end_frame": 30}],
                  "cached": True, "elapsed_sec": 0.0}
        recorder = []
        pipeline = stub_pipeline(monkeypatch, recorder, cached=cached)

        result = pipeline.run_match(pipeline_state(tmp_path), "prj_1",
                                    lambda *args: None)

        assert recorder == [cached]
        assert result["cached"] is True
