"""检测编排的测试（不跑 ffmpeg、不调 AI）。

编排做的是"把两件事串起来"：切镜头 → 逐镜头判类别 → 合并区间。
两件事本身的行为在别处测，这里只测**串起来对不对**：
证据有没有翻成"换/不换"、镜头数超上限会不会提醒。

2026-11-14 起模型返回的是结构化证据（ShotVerdict），换不换由这里的规则合成，
所以 fake 分类器也要按证据给判断，测的是"证据 → 区间"这条链。
"""

from server.domain.video import (
    KIND_ACTION,
    KIND_OTHER,
    KIND_TALKING,
    DetectionConfig,
    Shot,
    detect_broll_segments,
    detect_layout,
    finish_detection,
)
from server.domain.video.brolls import ShotVerdict
from server.domain.video.detector import KEEP_ON_FAILURE_SCENE, MAX_SHOTS
from server.domain.video.plan import units_from_detection

FPS = 30
# 4 秒 @30fps，DetectionConfig.max_broll_sec 的默认值
MAX_FRAMES = 120


def shots_of(*spans):
    return lambda video, start, end, fps: [Shot(a, b) for a, b in spans]


def evidence(person=True, facing=False, mouth=False, body=False,
             demo=False, talk=False, full_body=False, watermark=False) -> dict:
    return {"person": person, "facing_camera": facing, "mouth_moving": mouth,
            "body_moving": body, "demo_scene": demo, "talk_to_camera": talk,
            "full_body": full_body, "watermark": watermark}


def talking(**overrides) -> ShotVerdict:
    """对镜头讲话：有人、正脸、嘴在动、正脸近景对镜讲（这是该保留的口播）。"""
    values = dict(person=True, facing=True, mouth=True, talk=True)
    values.update(overrides)
    return ShotVerdict(kind=KIND_TALKING, scene="讲话的画面", evidence=evidence(**values))


def action(**overrides) -> ShotVerdict:
    """做动作/演示：这是该换的空镜。"""
    values = dict(person=True, facing=False, body=True, demo=True,
                  full_body=True)
    values.update(overrides)
    return ShotVerdict(kind=KIND_ACTION, scene="做动作的画面", evidence=evidence(**values))


def classify_with(verdicts: list[ShotVerdict]):
    """按调用顺序依次返回给定的判断。"""
    calls = {"n": 0}

    def classify(video, shot, fps):
        verdict = verdicts[min(calls["n"], len(verdicts) - 1)]
        calls["n"] += 1
        return verdict

    return classify


class TestPipeline:
    def test_讲话的镜头不换(self):
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking()]))

        assert result.replaceable == []

    def test_做动作的镜头要换(self):
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]))

        assert len(result.replaceable) == 1
        assert (result.replaceable[0].start_frame,
                result.replaceable[0].end_frame) == (300, 600)

    def test_没有主要人物的其他镜头也要换(self):
        """没有主要人物的画面（纯素材、文字卡）当然要换。"""
        other = ShotVerdict(kind=KIND_OTHER, scene="文字卡",
                            evidence=evidence(person=False))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([other]))

        assert len(result.replaceable) == 1

    def test_连着的做动作合成一段(self):
        result = detect_broll_segments(
            "v.mp4", 1200, FPS,
            shots_of((300, 600), (600, 900)),
            classify_with([action(), action()]))

        assert len(result.replaceable) == 1
        assert result.replaceable[0].shots == 2

    def test_讲话把动作切成两段(self):
        result = detect_broll_segments(
            "v.mp4", 1500, FPS,
            shots_of((300, 600), (600, 900), (900, 1200)),
            classify_with([action(), talking(), action()]))

        assert len(result.replaceable) == 2

    def test_画面描述跟着区间一起交出来(self):
        """界面要显示"这段在干什么"，好让剪辑师判断换什么素材。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]))

        assert result.replaceable[0].reasons == ["做动作的画面"]

    def test_统计镜头数(self):
        result = detect_broll_segments(
            "v.mp4", 1500, FPS,
            shots_of((300, 600), (600, 900), (900, 1200)),
            classify_with([talking(), action(), action()]))

        assert result.total_shots == 3
        assert result.talking_shots == 1


class TestEvidenceRules:
    """模型只给事实，换不换由规则算。2026-11-22 D2：口播保护 + 演示可换。"""

    def test_近景对镜讲话保留(self):
        """正脸近景、对镜讲解：口播保护最高优先。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking(full_body=False)]))

        assert result.replaceable == []

    def test_边走边说保留(self):
        """场景②：身体在动，但 talk_to_camera=true 就还是口播，不能换。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking(body=True, full_body=True)]))

        assert result.replaceable == []

    def test_自拍边走边说保留(self):
        """场景③：拿手机自拍边走边说 —— 有角标水印也还是口播。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking(body=True, watermark=True)]))

        assert result.replaceable == []

    def test_全身展示加嘴动可换(self):
        """2026-11-20 审计 B1：全身展示、嘴上在讲解 → 可换，不再被"嘴动"一票保留。"""
        showing = ShotVerdict(kind=KIND_TALKING, scene="全身展示身材",
                              evidence=evidence(facing=True, mouth=True, body=True,
                                                full_body=True, talk=False))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([showing]))

        assert len(result.replaceable) == 1

    def test_演示场景即使嘴在动也换(self):
        """做演示/展示身材时人也会说话，但用户要换 —— 重点在演示（talk=false）。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking(demo=True, body=True, talk=False)]))

        assert len(result.replaceable) == 1

    def test_全身展示加嘴动_模型给demo证据也换(self):
        """全身演示、嘴在动：demo_scene=true 就该换（这是用户要的利益点空镜）。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking(demo=True, body=True, mouth=True, talk=False)]))

        assert len(result.replaceable) == 1

    def test_对镜整理仪容展示气质可换(self):
        """2026-11-22 d42 真实漏镜：模型把对镜展示气质填成 talk=true、demo=false。

        口镜/整理仪容是"给人看"的效果展示，不能因为 talk 标错就保留。
        """
        showing = ShotVerdict(kind=KIND_TALKING,
                              scene="红衣女子对着镜子整理仪容，微笑讲解",
                              evidence=evidence(facing=True, mouth=True, talk=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([showing]))

        assert len(result.replaceable) == 1
        from server.domain.video.detector import _decide
        score, kind, _ = _decide(showing)
        assert (score, kind) == (0.85, KIND_ACTION)

    def test_面对镜头讲解展示气质可换(self):
        """d42 第二段：口播里带着"展示气质"动作 —— 仍然是展示镜头，可换。"""
        showing = ShotVerdict(kind=KIND_TALKING,
                              scene="红色旗袍女士面对镜头讲解，配合手势展示气质",
                              evidence=evidence(facing=True, mouth=True, talk=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([showing]))

        assert len(result.replaceable) == 1

    def test_展示穿搭和前后对比可换(self):
        showing = ShotVerdict(kind=KIND_TALKING,
                              scene="在镜头前展示穿搭，前后对比给观众看",
                              evidence=evidence(facing=True, mouth=True, talk=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([showing]))

        assert len(result.replaceable) == 1

    def test_老师正脸讲知识不被误换(self):
        """口播保护的边界：讲知识/讲原理的老师口播，不能因为 scene 里带词就换。"""
        teaching = ShotVerdict(kind=KIND_TALKING,
                               scene="老师正脸对镜头讲解普拉提的发力原理",
                               evidence=evidence(facing=True, mouth=True, talk=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([teaching]))

        assert result.replaceable == []

    def test_老师讲课程价格不被误换(self):
        teaching = ShotVerdict(kind=KIND_TALKING,
                               scene="老师讲解课程价格和报名方式，引导私信",
                               evidence=evidence(facing=True, mouth=True, talk=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([teaching]))

        assert result.replaceable == []

    def test_老师讲体态问题不算展示(self):
        """只提"体态"不算展示：没有对镜/展示/穿搭这类"给人看"的词就保留。"""
        teaching = ShotVerdict(kind=KIND_TALKING,
                               scene="老师正脸对镜头讲解体态问题的成因",
                               evidence=evidence(facing=True, mouth=True, talk=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([teaching]))

        assert result.replaceable == []

    def test_口播证据压过演示证据(self):
        """talk_to_camera 是最硬的保护：模型同时给了演示也保留（拿不准按口播）。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([talking(demo=True, talk=True)]))

        assert result.replaceable == []

    def test_全身展示但身体没动就保留(self):
        """规划口径：只有"全身 + 身体在动"才换；站定摆拍算拿不准，第一镜按保留。"""
        still = ShotVerdict(kind=KIND_ACTION, scene="站定展示",
                            evidence=evidence(facing=True, full_body=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([still]))

        assert result.replaceable == []

    def test_背对做动作且有全身证据要换(self):
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([ShotVerdict(kind=KIND_ACTION,
                                       evidence=evidence(facing=False, body=True,
                                                         full_body=True))]))

        assert len(result.replaceable) == 1

    def test_背对做动作但没全身证据就保留(self):
        """没有演示、也不是全身：不再按"背对就换"一刀切，倒向保留。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([ShotVerdict(kind=KIND_ACTION,
                                       evidence=evidence(facing=False, body=True,
                                                         full_body=False))]))

        assert result.replaceable == []

    def test_正对镜头但没在讲也没演示_拿不准时跟上一段走(self):
        """0.5 落在滞回中间：前一镜是空镜就继续空镜，不做边界抖动。"""
        unclear = ShotVerdict(kind=KIND_TALKING, scene="静止人像",
                              evidence=evidence(facing=True))
        result = detect_broll_segments(
            "v.mp4", 1200, FPS, shots_of((300, 600), (600, 900)),
            classify_with([action(), unclear]))

        assert [(item.start_frame, item.end_frame) for item in result.replaceable] == [
            (300, 900)]

    def test_拿不准时第一镜按保留(self):
        unclear = ShotVerdict(kind=KIND_TALKING, scene="静止人像",
                              evidence=evidence(facing=True))
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([unclear]))

        assert result.replaceable == []

    def test_结构化证据缺失时按没判稳保留(self):
        """模型只回类别：不拿 kind 猜着换（宁可少换，也不误盖口播）。"""
        for kind in (KIND_TALKING, KIND_ACTION):
            bare = ShotVerdict(kind=kind, scene="没给证据")
            result = detect_broll_segments(
                "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([bare]))

            assert result.replaceable == []

    def test_旧数据缺新字段按没判稳保留(self):
        """旧缓存/旧测试数据只有老六字段：不能套新规则，按没判稳 → 保留。"""
        old = ShotVerdict(kind=KIND_ACTION, scene="全身展示",
                          evidence={"person": True, "facing_camera": True,
                                    "mouth_moving": True, "body_moving": True,
                                    "demo_scene": True, "watermark": False})
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([old]))

        assert result.replaceable == []

    def test_没判稳的镜头按保留并提醒(self):
        unsteady = ShotVerdict(kind=KIND_TALKING, scene=KEEP_ON_FAILURE_SCENE)
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)), classify_with([unsteady]))

        assert result.replaceable == []
        assert result.warnings == ("有 1 个镜头模型没判稳，已按保留处理（没有换）",)


def fine_shots_of(*spans):
    """假装低阈值细切在这些边界上切开了。返回的镜头会被按内部起点使用。"""
    return lambda video, start, end, fps: [Shot(a, b) for a, b in spans]


class TestFineSplit:
    """长空镜内部二次细切：一个粗镜头里的几个动作要各自成段，每段不超 4 秒。

    为什么必须细切：用户那条片子的 24.17–31.53s 是一个粗镜头（threshold=32 没在这里切），
    但画面里是老师的好几个椅子动作，整段只换一条素材，看起来就是一个镜头播到底。
    """

    def test_长空镜按内部边界切成多段(self):
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]),
            detect_fine_shots=fine_shots_of((300, 400), (400, 600)))

        assert [(shot.start_frame, shot.end_frame) for shot in result.shots] == [
            (300, 400), (400, 500), (500, 600)]

    def test_没有内部边界时均分兜底(self):
        """fine detector 一段都没切出来时也不能整段 10 秒换一条素材。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]),
            detect_fine_shots=fine_shots_of((300, 600)))

        assert [(shot.start_frame, shot.end_frame) for shot in result.shots] == [
            (300, 400), (400, 500), (500, 600)]

    def test_细切后的分镜单元都不超过4秒(self):
        """配镜单元就是按这些镜头边界切的 —— 这才是用户真正看到的段。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]),
            detect_fine_shots=fine_shots_of((300, 400), (400, 600)))

        units = units_from_detection(result)

        assert [unit.frames for unit in units] == [100, 100, 100]

    def test_细镜头继承类别和画面描述(self):
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]),
            detect_fine_shots=fine_shots_of((300, 600)))

        assert result.kinds == (KIND_ACTION,) * 3
        assert result.scenes == ("做动作的画面",) * 3

    def test_非空镜镜头不细切(self):
        calls: list[tuple[int, int]] = []

        def fine(video, start, end, fps):
            calls.append((start, end))
            return [Shot(start, end)]

        result = detect_broll_segments(
            "v.mp4", 1200, FPS, shots_of((300, 600), (600, 900)),
            classify_with([talking(), action()]),
            detect_fine_shots=fine)

        assert calls == [(600, 900)], "讲话镜头是保留的原片画面，切它没意义"
        assert result.shots[0] == Shot(300, 600)

    def test_短空镜不细切(self):
        def boom(video, start, end, fps):
            raise AssertionError("不超过 4 秒的空镜不该再切")

        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 400)),
            classify_with([action()]), detect_fine_shots=boom)

        assert result.shots == (Shot(300, 400),)

    def test_最长时长可以外置(self):
        """2 秒上限 → 10 秒的粗镜头均分成 5 段，每段 60 帧。"""
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]),
            config=DetectionConfig(max_broll_sec=2.0),
            detect_fine_shots=fine_shots_of((300, 600)))

        assert [shot.frames for shot in result.shots] == [60] * 5

    def test_不传细切器就是老行为(self):
        result = detect_broll_segments(
            "v.mp4", 900, FPS, shots_of((300, 600)),
            classify_with([action()]))

        assert result.shots == (Shot(300, 600),)


class TestCutFromStart:
    def test_从片头第0帧开始切镜头(self):
        seen: list[int] = []

        def detector(video, start, end, fps):
            seen.append(start)
            return [Shot(start, end)]

        detect_broll_segments("v.mp4", 900, FPS, detector,
                              classify_with([talking()]))

        assert seen == [0]

    def test_镜头超过上限要给提醒(self):
        """长片超过 max_shots 时不能静默截断：要告诉用户后面没分析。"""
        many = [Shot(index * 10, (index + 1) * 10) for index in range(MAX_SHOTS + 1)]

        result = detect_broll_segments(
            "v.mp4", 3000, FPS, lambda *args: many,
            classify_with([action()]))

        assert result.total_shots == MAX_SHOTS
        assert any("超过处理上限" in warning for warning in result.warnings)


class TestTwoStep:
    """切镜头和问模型拆成两步后，结果必须和一步跑完全一致。

    拆两步是为了让"判镜头"和"读字幕"能同时跑（2026-11-05 提速）；
    一旦两步拼出来的检测结果变了，配镜会跟着变，所以这里钉死。
    """

    def _args(self):
        return {
            "video": "v.mp4", "total_frames": 1200, "fps": FPS,
            "detect_shots": shots_of((300, 600), (700, 900)),
            "config": DetectionConfig(),
            "on_shot": None,
            "detect_fine_shots": None,
        }

    def test_两步结果和一步一致(self):
        one = detect_broll_segments(**self._args(),
                                    classify=classify_with([action(), talking()]))
        layout = detect_layout("v.mp4", 1200, FPS,
                               shots_of((300, 600), (700, 900)))
        two = finish_detection("v.mp4", FPS, layout,
                               classify_with([action(), talking()]))

        assert two.to_dict() == one.to_dict()
        assert two.shots == one.shots
        assert two.kinds == one.kinds
