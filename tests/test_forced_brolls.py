"""文案强制换镜：助教硬分类 + 体系卖点（纯老师口播不强制） + 不动 CTA。

真实基线用工程3（prj_598d18b1d927 / 上传/3）的检测、脚本、分类缓存；
单测用假数据，不依赖网络。
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.domain.video.brolls import BrollInterval, Shot
from server.domain.video.detector import DetectionResult
from server.domain.video.forced_brolls import (apply_forced, force_brolls,
                                               mark_required)
from server.domain.video.materials import MaterialProfile
from server.domain.video.pieces import split_blocks
from server.domain.video.plan import units_from_detection
from server.domain.video.project import Category, Project, ProjectCatalog
from server.domain.video.retrieval import PrefilterConfig, prefilter
from server.domain.video.script import Caption, VideoScript
from server.domain.video.style import StyleProfile, StyleUnit

ROOT = Path(__file__).resolve().parents[1]
WS = ROOT / "workspace"
D42_DIGEST = "1024894528439973d0ba29908b1a9eedb2012d74061843d7e7c0fa5a7fab5d56"

PROJECT = Project(
    id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",),
    teacher_categories=("示例老师甲老师带学员练习",),
    categories=(Category("示例老师甲老师带学员练习", "老师和学员一起练"),
                Category("多宫格空镜", "多宫格汇总"),
                Category("助教老师", "助教带练答疑"),
                Category("对着手机练习", "居家对手机"),
                Category("利益点", "身材展示")),
)


def detection_of(shots, kinds, scenes, replaceable=()):
    return DetectionResult(
        total_frames=shots[-1][1] if shots else 0,
        total_shots=len(shots), talking_shots=0,
        replaceable=[BrollInterval(start_frame=a, end_frame=b, confidence=1.0, shots=1)
                     for a, b in replaceable],
        shots=tuple(Shot(a, b) for a, b in shots), kinds=tuple(kinds),
        scenes=tuple(scenes))


def captions_of(*rows):
    return [Caption(start, end, text) for start, end, text in rows]


def pure_talk(_shot):
    return "讲话", {"person": True, "facing_camera": True, "mouth_moving": True,
                    "body_moving": False, "demo_scene": False,
                    "talk_to_camera": True, "full_body": False, "watermark": False}


def full_body_talk(_shot):
    return "讲话", {"person": True, "facing_camera": True, "mouth_moving": True,
                    "body_moving": False, "demo_scene": False,
                    "talk_to_camera": True, "full_body": True, "watermark": False}


def _real_outcome():
    cache = WS / "shot_classifications.json"
    scripts = WS / "video_scripts.json"
    if not cache.is_file() or not scripts.is_file():
        pytest.skip("本地没有工程3 的检测/脚本缓存")
    detection = None
    for path in (WS / "detection_cache").glob("*.json"):
        payload = json.loads(path.read_text(encoding="utf-8"))
        det = payload.get("detection") or {}
        if det.get("total_frames") == 1190:
            from server.infra.video import detection_store
            detection = detection_store.from_dict(det, 30.0)
            break
    if detection is None:
        pytest.skip("本地没有工程3 的检测缓存")
    items = json.loads(scripts.read_text(encoding="utf-8"))["items"]
    key = next((item for item in items if item.startswith("上传/3@")), None)
    if key is None:
        pytest.skip("本地没有工程3 的脚本缓存")
    script = VideoScript.from_dict(items[key])
    project = ProjectCatalog.from_dict(
        json.loads((ROOT / "config/projects.json").read_text(encoding="utf-8"))
    ).by_id("普拉提")
    from server.infra.video import classify_cache
    verdicts = classify_cache.verdicts_of(cache, D42_DIGEST)

    def lookup(shot):
        for (start, end), verdict in verdicts.items():
            if start <= shot.start_frame and shot.end_frame <= end:
                return verdict.kind, verdict.evidence or {}
        return None

    return force_brolls(detection, script.captions, project, evidence_of=lookup)


@pytest.fixture(scope="module")
def outcome():
    return _real_outcome()


class TestRealProject3:
    """工程3 真实缓存基线：漏的两段必须补，CTA 不许动。"""

    def test_漏的两段都补上了(self, outcome):
        spans = [(span.start_frame, span.end_frame) for span in outcome.spans]
        assert (308, 380) in spans
        assert (977, 1063) in spans

    def test_不误换_自我介绍_CTA(self, outcome):
        """0-130 自我介绍、780-977 领取/不限年龄、1132-1190 报名 CTA 都不许 forced。"""
        for start, end in ((0, 130), (780, 977), (1132, 1190)):
            assert not any(span.start_frame < end and start < span.end_frame
                           for span in outcome.spans), f"{start}-{end} 被误换"

    def test_硬指定分类(self, outcome):
        by_span = {(span.start_frame, span.end_frame): span for span in outcome.spans}
        system = by_span[(308, 380)]
        assert system.required_category == ""
        assert set(system.candidate_categories) == {"示例老师甲老师带学员练习", "多宫格空镜"}
        assert "助教" in by_span[(977, 1063)].required_category

    def test_并入replaceable并在强制段起止切开(self, outcome):
        intervals = [(item.start_frame, item.end_frame) for item in outcome.replaceable]
        assert (308, 380) in intervals
        assert (977, 1063) in intervals
        assert (780, 977) not in intervals
        assert not any(start <= 800 and 900 <= end for start, end in intervals), \
            "780-977 CTA 不能被卷进任何空镜段"


class TestRules:
    def test_体系卖点_纯老师口播不强制(self):
        detection = detection_of([(0, 100)], ["讲话"], ["老师正对镜头讲解"])
        script = captions_of((0, 50, "这个由我开创的"), (50, 100, "普拉提体系"))

        outcome = force_brolls(detection, script, PROJECT, evidence_of=pure_talk)

        assert outcome.spans == ()

    def test_体系卖点_fullbody教学场景强制_两类里软选(self):
        detection = detection_of([(0, 100)], ["讲话"], ["教练带学员练"])
        script = captions_of((0, 50, "这个由我开创的"), (50, 100, "普拉提体系"))

        outcome = force_brolls(detection, script, PROJECT, evidence_of=full_body_talk)

        span = outcome.spans[0]
        assert (span.start_frame, span.end_frame) == (0, 100)
        assert span.required_category == ""
        assert set(span.candidate_categories) == {"示例老师甲老师带学员练习", "多宫格空镜"}

    def test_助教文案即使纯口播也强制_且硬分类(self):
        detection = detection_of([(0, 100)], ["讲话"], ["女士对镜头讲解"])
        script = captions_of((0, 50, "有助教老师一对一的"), (50, 100, "为你在线答疑"))

        outcome = force_brolls(detection, script, PROJECT, evidence_of=pure_talk)

        assert [(span.start_frame, span.end_frame) for span in outcome.spans] == [(0, 100)]
        assert "助教" in outcome.spans[0].required_category

    def test_CTA文案不强制(self):
        detection = detection_of([(0, 200)], ["讲话"], ["男子对镜头讲解"])
        script = captions_of((0, 60, "已经放在视频下方了"), (60, 120, "不限年龄"),
                             (120, 160, "谁都可以领取"), (160, 200, "赶快点击下方链接报名吧"))

        outcome = force_brolls(detection, script, PROJECT, evidence_of=pure_talk)

        assert outcome.spans == ()

    def test_没有evidence时用scene兜底判断(self):
        teaching = detection_of([(0, 100)], ["讲话"], ["教练站在瑜伽教室面对学员讲解"])
        script = captions_of((0, 100, "普拉提体系"))
        assert force_brolls(teaching, script, PROJECT).spans

        talking = detection_of([(0, 100)], ["讲话"], ["老师正对镜头讲解"])
        assert force_brolls(talking, script, PROJECT).spans == ()

    def test_长镜头里命中行只扩到覆盖它的镜头(self):
        """命中在第二个镜头里，不能把前一个镜头/CTA 一起卷进来。"""
        detection = detection_of([(0, 100), (100, 200)], ["讲话", "讲话"],
                                 ["男子对镜头讲 CTA", "女士对镜头讲解"])
        script = captions_of((0, 60, "不限年龄"), (150, 200, "有助教老师答疑"))

        outcome = force_brolls(detection, script, PROJECT, evidence_of=pure_talk)

        assert [(span.start_frame, span.end_frame) for span in outcome.spans] == [(100, 200)]


class TestWiring:
    def test_切unit时强制边界会断开(self):
        detection = detection_of(
            [(0, 150), (150, 250), (250, 400)], ["讲话"] * 3,
            ["", "", ""], replaceable=[(0, 400)])
        force = force_brolls(detection, captions_of((150, 250, "普拉提体系")),
                             PROJECT, evidence_of=full_body_talk)
        applied = apply_forced(detection, force)

        units = units_from_detection(applied, cut_frames=force.cut_frames)

        assert [(unit.start_frame, unit.start_frame + unit.frames) for unit in units] == [
            (0, 150), (150, 250), (250, 400)]

    def test_mark_required贴硬分类(self):
        units = [StyleUnit(start_frame=150, frames=100), StyleUnit(start_frame=250, frames=50)]
        outcome = force_brolls(
            detection_of([(150, 250)], ["讲话"], [""]),
            captions_of((150, 250, "普拉提体系")), PROJECT, evidence_of=full_body_talk)

        marked = mark_required(units, outcome.spans)

        assert marked[0].required_category == ""
        assert set(marked[0].candidate_categories) == {"示例老师甲老师带学员练习", "多宫格空镜"}
        assert marked[1].candidate_categories == ()

    def test_素材片继承硬分类(self):
        from server.domain.video.pieces import split_blocks
        unit = StyleUnit(start_frame=0, frames=60, required_category="助教老师",
                         strategy="助教老师")
        pieces, _ = split_blocks([unit], [], 30.0,
                                 [SimpleNamespace(start_frame=0, end_frame=60)])

        assert pieces[0].required_category == "助教老师"


class TestHardRetrieval:
    def _profiles(self):
        return [
            MaterialProfile(asset_id="m_help", project="普拉提", group="助教老师",
                            frames=90, content_hash="h1"),
            MaterialProfile(asset_id="m_point", project="普拉提", group="利益点",
                            frames=90, content_hash="h2"),
        ]

    def test_强制分类硬过滤_不跨类(self):
        unit = StyleUnit(start_frame=0, frames=100, strategy="助教老师",
                         required_category="助教老师")

        result = prefilter(unit, "有助教老师一对一答疑", self._profiles(),
                           StyleProfile(film="f"), PROJECT, PrefilterConfig())

        assert [item.profile.group for item in result.ranked] == ["助教老师"]
        assert "强制换镜" in result.mode

    def test_体系卖点两类里软选_不锁死一个(self):
        profiles = [
            MaterialProfile(asset_id="m_help", project="普拉提", group="示例老师甲老师带学员练习",
                            frames=90, content_hash="h1"),
            MaterialProfile(asset_id="m_grid", project="普拉提", group="多宫格空镜",
                            frames=90, content_hash="h2"),
            MaterialProfile(asset_id="m_point", project="普拉提", group="利益点",
                            frames=90, content_hash="h3"),
        ]
        unit = StyleUnit(start_frame=0, frames=100, strategy="示例老师甲老师带学员练习",
                         candidate_categories=("示例老师甲老师带学员练习", "多宫格空镜"))

        result = prefilter(unit, "这个由我开创的普拉提体系", profiles,
                           StyleProfile(film="f"), PROJECT, PrefilterConfig())

        groups = {item.profile.group for item in result.ranked}
        assert groups == {"示例老师甲老师带学员练习", "多宫格空镜"}
        assert "两类里软选" in result.mode

    def test_强制分类没有素材就空_不放宽到全项目(self):
        unit = StyleUnit(start_frame=0, frames=100, strategy="助教老师",
                         required_category="助教老师")
        profiles = [MaterialProfile(asset_id="m_point", project="普拉提",
                                    group="利益点", frames=90, content_hash="h2")]

        result = prefilter(unit, "有助教老师答疑", profiles,
                           StyleProfile(film="f"), PROJECT, PrefilterConfig())

        assert result.ranked == ()
        assert "没有可用素材" in result.mode
