"""3.3 细切后重新打标：每段 scene 要自己的，"走路背影"不能永远继承父镜头。

2026-11-20 审计 B3：一个 4 秒+ 的粗镜头里可能先室内对手机、后室外走路背影；
细切后两段原来共用父镜头那一份 scene/kind/score，后面打标/配镜全按前半段走。
"""

from server.domain.video import KIND_ACTION, KIND_TALKING, DetectionConfig, Shot
from server.domain.video.brolls import ShotVerdict
from server.domain.video.detector import detect_broll_segments
from server.domain.video.long_brolls import split_long_brolls

FPS = 30
MAX_FRAMES = 120  # 4 秒 @30fps


def fine_at(*spans):
    """假装低阈值细切在这些边界上切开了。"""
    return lambda video, start, end, fps: [Shot(a, b) for a, b in spans]


def coarse(*spans):
    """粗切：整条片子就这些镜头。"""
    return lambda video, start, end, fps: [Shot(a, b) for a, b in spans]


def action_verdict(scene: str) -> ShotVerdict:
    return ShotVerdict(kind=KIND_ACTION, scene=scene,
                       evidence={"person": True, "facing_camera": False,
                                 "mouth_moving": False, "body_moving": True,
                                 "demo_scene": True, "talk_to_camera": False,
                                 "full_body": True, "watermark": False})


def describer_of(*scenes):
    """按调用顺序回不同的 scene；调用次数超过给的数量就复用最后一条。"""
    calls: list[tuple[int, int]] = []
    values = list(scenes)

    def describe(video, shot, fps):
        calls.append((shot.start_frame, shot.end_frame))
        scene = values[min(len(calls) - 1, len(values) - 1)]
        return KIND_ACTION, scene, 0.85

    describe.calls = calls
    return describe


class TestSplitLongBrolls:
    def test_细切两段不同画面_scene各归各的(self):
        describe = describer_of("室内对着手机练习", "室外走路背影")
        shots, kinds, scenes, scores = split_long_brolls(
            "v.mp4", FPS, [Shot(300, 540)], [KIND_ACTION], ["父镜头：室内"],
            [0.85], fine_at(), (KIND_TALKING,), DetectionConfig(),
            describe_piece=describe)

        assert [shot.start_frame for shot in shots] == [300, 420]
        assert scenes == ["室内对着手机练习", "室外走路背影"]
        assert kinds == [KIND_ACTION, KIND_ACTION]

    def test_讲话长镜头不触发补标(self):
        def boom(video, shot, fps):
            raise AssertionError("讲话镜头是保留的原片，不该补标")

        shots, _, scenes, _ = split_long_brolls(
            "v.mp4", FPS, [Shot(300, 540)], [KIND_TALKING], ["对镜头讲话"],
            [0.1], fine_at(), (KIND_TALKING,), DetectionConfig(),
            describe_piece=boom)

        assert [shot.start_frame for shot in shots] == [300]
        assert scenes == ["对镜头讲话"]

    def test_不超长的空镜不触发补标(self):
        def boom(video, shot, fps):
            raise AssertionError("不超过 4 秒的镜头不细切，也不补标")

        shots, _, scenes, _ = split_long_brolls(
            "v.mp4", FPS, [Shot(300, 400)], [KIND_ACTION], ["全身展示"],
            [0.85], fine_at(), (KIND_TALKING,), DetectionConfig(),
            describe_piece=boom)

        assert [shot.start_frame for shot in shots] == [300]
        assert scenes == ["全身展示"]

    def test_补标全片有次数上限_超了就继承父镜头(self):
        describe = describer_of("第一段", "第二段", "第三段", "第四段")
        shots, _, scenes, _ = split_long_brolls(
            "v.mp4", FPS,
            [Shot(300, 540), Shot(900, 1140)],
            [KIND_ACTION, KIND_ACTION], ["父镜头A", "父镜头B"], [0.85, 0.85],
            fine_at(), (KIND_TALKING,), DetectionConfig(max_relabel_shots=2),
            describe_piece=describe)

        assert len(describe.calls) == 2, "预算用完就不能再问模型"
        assert scenes[:2] == ["第一段", "第二段"]
        assert scenes[2:] == ["父镜头B", "父镜头B"]

    def test_预算为0就完全继承老行为(self):
        def boom(video, shot, fps):
            raise AssertionError("预算 0 时不该补标")

        _, _, scenes, _ = split_long_brolls(
            "v.mp4", FPS, [Shot(300, 540)], [KIND_ACTION], ["父镜头"],
            [0.85], fine_at(), (KIND_TALKING,),
            DetectionConfig(max_relabel_shots=0), describe_piece=boom)

        assert scenes == ["父镜头", "父镜头"]

    def test_补标调用失败就退回继承值_不拖垮检测(self):
        def boom(video, shot, fps):
            raise RuntimeError("模型挂了")

        shots, kinds, scenes, scores = split_long_brolls(
            "v.mp4", FPS, [Shot(300, 540)], [KIND_ACTION], ["父镜头"],
            [0.85], fine_at(), (KIND_TALKING,), DetectionConfig(),
            describe_piece=boom)

        assert len(shots) == 2
        assert scenes == ["父镜头", "父镜头"]
        assert kinds == [KIND_ACTION, KIND_ACTION]
        assert scores == [0.85, 0.85]

    def test_不给补标器保持老行为(self):
        _, _, scenes, _ = split_long_brolls(
            "v.mp4", FPS, [Shot(300, 540)], [KIND_ACTION], ["父镜头"],
            [0.85], fine_at(), (KIND_TALKING,), DetectionConfig())

        assert scenes == ["父镜头", "父镜头"]


class TestDetectionWiring:
    """detect_broll_segments 要把现有分类器接成补标器（不另造调用链）。"""

    def test_细切段用分类器自己的scene(self):
        def classify(video, shot, fps):
            if shot.start_frame == 300:
                return action_verdict("室内对着手机练习")
            return action_verdict("室外走路背影")

        result = detect_broll_segments(
            "v.mp4", 1200, FPS, coarse((300, 540)), classify,
            detect_fine_shots=fine_at())

        assert [(shot.start_frame, shot.end_frame) for shot in result.shots] == [
            (300, 420), (420, 540)]
        assert result.scenes == ("室内对着手机练习", "室外走路背影")

    def test_补标改变裁决时以补标为准(self):
        """细切段如果其实是口播，重新判出来就该保留那段（不被子镜头继承骗过去）。"""
        def classify(video, shot, fps):
            if shot.start_frame == 420:
                return ShotVerdict(kind=KIND_TALKING, scene="对镜头讲话",
                                   evidence={"person": True, "facing_camera": True,
                                             "mouth_moving": True, "body_moving": False,
                                             "demo_scene": False, "talk_to_camera": True,
                                             "full_body": False, "watermark": False})
            return action_verdict("全身展示")

        result = detect_broll_segments(
            "v.mp4", 1200, FPS, coarse((300, 540)), classify,
            detect_fine_shots=fine_at())

        assert result.kinds == (KIND_ACTION, KIND_TALKING)
        assert [(item.start_frame, item.end_frame) for item in result.replaceable] == [
            (300, 420)]

    def test_默认预算按镜头数上限(self):
        assert DetectionConfig().max_relabel_shots == 200
