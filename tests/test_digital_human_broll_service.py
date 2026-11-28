"""数字人 P2 排空镜服务：plan 的 MIMO 接线、apply 的建工程/重建/覆盖、整轨字幕。

模型调用一律换成假 ask_json（不打真实网络）；任务存储和工程状态用临时目录 +
简单的假对象。这里盯的是"service 把纯函数、模型和工程仓库接对了没有"，
纯函数本身的规则由 test_digital_human_placement / test_digital_human_transcript 守。
"""

import json
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

import server.api.digital_human_broll_service as broll_service
from server.domain.digital_human.transcript import DROP_CHARS
from server.domain.video.project import ProjectCatalog
from server.domain.video.subtitle_reflow import MAX_CUE_CELLS, display_width
from server.infra.project import FileProjectRepository

ROOT = Path(__file__).resolve().parent.parent

#: 前两句是保护段，后面有痛点/时间/效果/课程；规则兜底也应该排得出空镜。
PLAN_TEXT = ("我再说一遍！五六十岁的女人，肩颈照样僵硬，气色依旧蜡黄，"
             "每天20分钟在家跟着练，效果也能看得见，这次瑜伽精品课我手把手教学。")

MATERIALS = [
    {"project": "瑜伽", "asset_id": "run", "category": "户外运动",
     "duration_sec": 2.5, "summary": "户外跑步，跑得很累", "tags": ["跑步", "户外"]},
    {"project": "瑜伽", "asset_id": "neck", "category": "痛点/肩颈酸痛",
     "duration_sec": 2.0, "summary": "老师按压肩颈，学员僵硬酸痛", "tags": ["肩颈", "僵硬"]},
    {"project": "瑜伽", "asset_id": "face", "category": "痛点/面色暗黄",
     "duration_sec": 2.0, "summary": "面色暗黄、气色差的特写", "tags": ["气色", "脸色"]},
    {"project": "瑜伽", "asset_id": "phone", "category": "对着手机练习",
     "duration_sec": 2.0, "summary": "居家对着手机跟练", "tags": ["手机", "在家"]},
    {"project": "瑜伽", "asset_id": "walk", "category": "利益点/走路背影",
     "duration_sec": 2.0, "summary": "走路背影，体态挺拔", "tags": ["走路", "体态"]},
    {"project": "瑜伽", "asset_id": "teacher", "category": "示例老师乙老师单人体式",
     "duration_sec": 3.4, "summary": "示例老师乙老师一个人演示瑜伽体式", "tags": ["老师", "体式"]},
    {"project": "瑜伽", "asset_id": "pair", "category": "示例老师乙老师带学员练习",
     "duration_sec": 3.2, "summary": "示例老师乙老师手把手带学员练习", "tags": ["老师", "学员"]},
    {"project": "瑜伽", "asset_id": "student", "category": "素人体式/单人练习",
     "duration_sec": 2.0, "summary": "素人一个人在家练动作", "tags": ["素人", "在家"]},
]

TASK_ID = "a" * 32
DURATION_FRAMES = 480


class FakeStore:
    """只实现 service 用到的两个方法：读任务、更新任务字段。"""

    def __init__(self, video_path: str = "") -> None:
        self.task = {
            "id": TASK_ID, "status": "ready", "text": PLAN_TEXT,
            "title": "数字人成片", "video_path": video_path,
            "broll_project_id": "", "duration_sec": 16.0,
        }

    def get(self, task_id: str) -> dict:
        return dict(self.task) if task_id == TASK_ID else None

    def update(self, task_id: str, **fields) -> dict:
        self.task.update(fields)
        return dict(self.task)


class FakeConfig:
    def __init__(self, catalog, key: str = "") -> None:
        self.projects = catalog
        self.vision_api_key = key

    def has_vision_key(self) -> bool:
        return bool(self.vision_api_key)


def _catalog() -> ProjectCatalog:
    data = json.loads((ROOT / "config" / "projects.json").read_text(encoding="utf-8"))
    return ProjectCatalog.from_dict(data)


@pytest.fixture(autouse=True)
def _no_vad(monkeypatch):
    """单测不跑 ffmpeg/Silero：默认让 VAD 返回空，走字宽兜底。"""
    monkeypatch.setattr(broll_service, "_speech_spans", lambda task: [])


@pytest.fixture
def store(tmp_path) -> FakeStore:
    video = tmp_path / "digital.mp4"
    video.write_bytes(b"x")
    return FakeStore(str(video))


@pytest.fixture
def state(tmp_path):
    return SimpleNamespace(repository=FileProjectRepository(tmp_path / "projects"),
                           library_factory=lambda ids: None, probe=None)


@pytest.fixture
def make_service(tmp_path, store, state):
    def factory(key: str = ""):
        return broll_service.DigitalHumanBrollService(
            tmp_path / "dh", store, lambda: MATERIALS,
            lambda: FakeConfig(_catalog(), key), state_provider=lambda: state)
    return factory


@pytest.fixture
def service(make_service):
    return make_service()


def _fake_apply_source(timeline, asset_id, library, probe):
    timeline.duration_frames = DURATION_FRAMES
    timeline.fps = Fraction(30)
    timeline.base = {"asset_id": asset_id}
    return timeline


@pytest.fixture
def patched_apply(monkeypatch):
    monkeypatch.setattr(broll_service, "_register_video",
                        lambda state, video, task_id: "ast_digital")
    monkeypatch.setattr(broll_service, "apply_source", _fake_apply_source)


def _record(state, project_id):
    return state.repository.get(project_id)


class TestPlanMimo:
    def test_没配_key_走规则兜底并说明(self, service, store, monkeypatch):
        def boom(*args, **kwargs):
            raise AssertionError("没配 key 不该调模型")

        monkeypatch.setattr(broll_service, "ask_json", boom)

        plan = service.plan(TASK_ID)

        assert plan["planner"] == "rules"
        assert any("没配 MIMO key" in warning for warning in plan["warnings"])
        assert plan["segments"]
        assert store.task["broll_status"] == "ready"
        assert store.task["broll_project"] == "瑜伽"
        assert store.task["broll_segment_count"] == len(plan["segments"])
        assert store.task["broll_generated_at"] == plan["generated_at"]

    def test_有_key_时按模型判断装配(self, make_service, monkeypatch):
        seen = {}

        def fake_ask_json(frames, prompt, *, check=None, key="", max_tokens=600,
                          thinking=""):
            seen.update(frames=frames, prompt=prompt, check=check, key=key,
                        max_tokens=max_tokens, thinking=thinking)
            return {"plan": [{"clause": 2, "broll": True,
                              "category": "痛点/肩颈酸痛", "split": 1,
                              "reason": "肩颈僵硬"}]}

        monkeypatch.setattr(broll_service, "ask_json", fake_ask_json)

        plan = make_service("mimo-key").plan(TASK_ID)

        assert plan["planner"] == "mimo"
        assert [segment["category"] for segment in plan["segments"]] == ["痛点/肩颈酸痛"]
        assert plan["segments"][0]["reason"] == "肩颈僵硬"
        assert seen["frames"] == []
        assert seen["key"] == "mimo-key"
        assert seen["max_tokens"] == 3000
        assert seen["thinking"] == "disabled"
        assert seen["check"] is broll_service.decisions_ok
        assert "候选素材" in seen["prompt"]

    def test_模型没返回时用规则并说明(self, make_service, monkeypatch):
        monkeypatch.setattr(broll_service, "ask_json", lambda *args, **kwargs: None)

        plan = make_service("mimo-key").plan(TASK_ID)

        assert plan["planner"] == "rules"
        assert any("MIMO 没返回有效判断" in warning for warning in plan["warnings"])

    def test_模型调用失败时用规则并说明(self, make_service, monkeypatch):
        def boom(*args, **kwargs):
            raise broll_service.VisionUnavailable("连不上模型服务")

        monkeypatch.setattr(broll_service, "ask_json", boom)

        plan = make_service("mimo-key").plan(TASK_ID)

        assert plan["planner"] == "rules"
        assert any("MIMO 调用失败" in warning for warning in plan["warnings"])
        assert plan["segments"]

    def test_模型给非法分类时丢掉并兜底(self, make_service, monkeypatch):
        monkeypatch.setattr(broll_service, "ask_json", lambda *args, **kwargs: {
            "plan": [{"clause": 2, "category": "不存在的分类", "split": 1}]})

        plan = make_service("mimo-key").plan(TASK_ID)

        assert plan["planner"] == "rules"
        assert any("合法分类" in warning for warning in plan["warnings"])
        assert any("规则兜底" in warning for warning in plan["warnings"])

    def test_方案落盘带planner(self, service):
        service.plan(TASK_ID)

        view = service.view(TASK_ID)

        assert view["status"] == "ready"
        assert view["planner"] == "rules"
        assert view["generated_at"]
        assert view["project_id"] == "瑜伽"


class TestApply:
    def test_新建工程是数字人类型(self, service, state, store, patched_apply):
        plan = service.plan(TASK_ID)

        result = service.apply(TASK_ID)

        record = _record(state, result["project_id"])
        assert record.resolved_kind == "digital_human"
        assert record.timeline["meta"]["digital_task_id"] == TASK_ID
        assert record.timeline["meta"]["digital_plan_at"] == plan["generated_at"]
        assert result["editor_href"] == f"#/p/{result['project_id']}/edit"
        assert store.task["broll_project_id"] == result["project_id"]

    def test_字幕整轨覆盖且去标点不超宽(self, service, state, patched_apply):
        service.plan(TASK_ID)

        result = service.apply(TASK_ID)

        subtitles = _record(state, result["project_id"]).timeline["subtitles"]
        lines = subtitles["lines"]
        assert subtitles["enabled"] is True
        assert subtitles["style_source"] == {"kind": "digital_human"}
        assert subtitles["style"]
        assert lines
        assert lines[0]["start_frame"] == 0
        assert lines[-1]["end_frame"] == DURATION_FRAMES
        assert all(left["end_frame"] == right["start_frame"]
                   for left, right in zip(lines, lines[1:]))
        assert all(not any(char in DROP_CHARS for char in line["text"])
                   for line in lines)
        assert all(display_width(line["text"]) <= MAX_CUE_CELLS for line in lines)
        assert [line["id"] for line in lines] == [f"sub_{index:03d}"
                                                  for index in range(len(lines))]

    def test_重复应用是幂等的(self, service, state, patched_apply):
        service.plan(TASK_ID)
        first = service.apply(TASK_ID)
        version = _record(state, first["project_id"]).version

        again = service.apply(TASK_ID)

        assert again == first
        assert _record(state, first["project_id"]).version == version

    def test_工程被删后重新应用会重建(self, service, state, store, patched_apply):
        service.plan(TASK_ID)
        first = service.apply(TASK_ID)
        state.repository.delete(first["project_id"])

        rebuilt = service.apply(TASK_ID)

        assert rebuilt["project_id"] != first["project_id"]
        assert store.task["broll_project_id"] == rebuilt["project_id"]
        assert _record(state, rebuilt["project_id"]).resolved_kind == "digital_human"

    def test_方案变了再应用会覆盖原工程(self, service, state, patched_apply):
        service.plan(TASK_ID)
        first = service.apply(TASK_ID)
        plan_path = service.root / TASK_ID / broll_service.PLAN_NAME
        data = json.loads(plan_path.read_text(encoding="utf-8"))
        data["generated_at"] = "2026-11-18T12:00:00+00:00"
        data["segments"] = []
        plan_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        refreshed = service.apply(TASK_ID)

        record = _record(state, first["project_id"])
        assert refreshed["project_id"] == first["project_id"]
        assert record.version == 2
        assert record.timeline["brolls"] == []
        assert record.timeline["meta"]["digital_plan_at"] == "2026-11-18T12:00:00+00:00"

    def test_没生成方案不能应用(self, service):
        with pytest.raises(broll_service.BrollError) as err:
            service.apply(TASK_ID)

        assert "先生成方案" in str(err.value)

    def test_有语音段时字幕边界吸到真实停顿(self, make_service, state,
                                          patched_apply, monkeypatch):
        """VAD 给了真实停顿，字幕边界就不能再按字宽均摊。"""
        spans = [(index * 1.5, index * 1.5 + 1.0) for index in range(12)]
        monkeypatch.setattr(broll_service, "_speech_spans", lambda task: spans)
        service = make_service()

        plan = service.plan(TASK_ID)
        result = service.apply(TASK_ID)

        lines = _record(state, result["project_id"]).timeline["subtitles"]["lines"]
        centers = [(start + end) / 2 for (_, end), (start, _) in zip(spans, spans[1:])]
        assert plan["timing"] == "vad-2"
        assert plan["speech_spans"][0] == [0.0, 1.0]
        # 第一条字幕的结束边界应该落在某个真实停顿附近，而不是按字宽算出来的位置
        first_end = lines[0]["end_frame"] / 30
        assert min(abs(first_end - center) for center in centers) <= 0.15

    def test_老工程重新应用会补字幕时间版本(self, service, state, patched_apply):
        service.plan(TASK_ID)
        first = service.apply(TASK_ID)
        record = _record(state, first["project_id"])
        timeline = dict(record.timeline)
        timeline["meta"].pop("digital_timing", None)
        state.repository.save_timeline(record.id, timeline, record.version)

        refreshed = service.apply(TASK_ID)

        record = _record(state, refreshed["project_id"])
        assert record.timeline["meta"]["digital_timing"] == "text-1"
        assert record.version >= 3
