"""分析链路提速 A：文本/OCR/分类关深度思考 + 分类二次确认收敛。

2026-11-19 用户问过"首问+讲话二次确认+没判稳补问有必要重复那么多次吗"。
处理原则（详见 docs/plans/ANALYSIS_SPEED_2026-11-19.md）：

  · 只回 JSON 的调用（文本任务、OCR、镜头分类）关掉 MiMo 的深度思考 ——
    它把 completion token 全花在 reasoning 上，实测快 5~9 倍、结论一致；
  · **例外：原片场景打标不关**（关掉后 B 片 2/8 段分类变化，会改配镜素材池）；
  · 镜头分类只对"证据不干净/矛盾"的讲话镜头再问一次，证据齐全的明确讲话
    不再无条件二次确认；没判稳的补问逻辑仍留在 domain 的 _retry_unsteady。

这里一个真实请求都不发：monkeypatch 掉各模块的 ask_json，钉住
"该关的调用都带 thinking='disabled'" 和"明确讲话只问一次"。
"""

from server.domain.video import KIND_ACTION, KIND_TALKING, Shot
from server.domain.video.brolls import ShotVerdict
from server.domain.video.copy_reading import CopyWindow
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.infra.video import (choose, classify, copy_reader, scene_labeler,
                                script_reader, sentence_grouper,
                                subcategory_labeler)

SHOT = Shot(start_frame=0, end_frame=90)

#: 证据齐全、每一项都指向"正脸近景对镜头讲"：这是不差分毫的明确讲话。
CLEAR_EVIDENCE = {"person": True, "facing_camera": True, "mouth_moving": True,
                  "body_moving": False, "demo_scene": False,
                  "talk_to_camera": True, "full_body": False, "watermark": False}
#: 判了讲话、但 talk_to_camera=false 且证据里还留着身体动作：不干净，值得再问一句。
UNCLEAR_EVIDENCE = {**CLEAR_EVIDENCE, "body_moving": True, "talk_to_camera": False}

CLEAR_TALKING = {"kind": KIND_TALKING, "scene": "对镜头讲话",
                 "evidence": dict(CLEAR_EVIDENCE)}


def make_project() -> Project:
    return Project(id="普拉提", teacher="魏峥", teachers=("魏峥",),
                   keywords=("普拉提",),
                   teacher_categories=("魏峥老师单人体式",),
                   categories=(Category("魏峥老师单人体式", "老师本人在演示"),
                               Category("痛点", "久坐酸痛")))


def capture_ask(monkeypatch, module, answer) -> list[dict]:
    """把某模块的 ask_json 换成记录器：不发网络，只收参数。"""
    seen: list[dict] = []

    def ask(frames, prompt, **kwargs):
        seen.append({"frames": len(frames), **kwargs})
        return answer

    monkeypatch.setattr(module, "ask_json", ask)
    return seen


class TestThinkingDisabled:
    """文本任务 + OCR + 分类：该关思考的调用都要带 thinking='disabled'。"""

    def test_句子分组关思考(self, monkeypatch):
        seen = capture_ask(monkeypatch, sentence_grouper, None)

        sentence_grouper._ask(["今天练习", "一个重要动作"], "k")

        assert seen and all(item["thinking"] == "disabled" for item in seen)

    def test_原片场景打标保持深度思考(self, monkeypatch):
        """这条链路**故意不关**思考：关掉后 B 片 2/8 段的分类会变，
        分类决定配镜素材池，选材跟着变 —— 宁可慢，不能动准确率。"""
        seen = capture_ask(monkeypatch, scene_labeler,
                           {"units": [{"n": 1, "category": "痛点",
                                       "intents": ["酸痛"]}]})

        result = scene_labeler.label_units("k", [("说腰疼", "画面在揉肩颈")],
                                           make_project())

        assert result[0]["strategy"] == "痛点"
        assert "thinking" not in seen[0]

    def test_子类打标关思考(self, monkeypatch):
        seen = capture_ask(monkeypatch, subcategory_labeler, None)
        row = {"start_frame": 0, "text": "肚子上的肉", "category": "痛点",
               "children": ["痛点/腰腹"]}

        subcategory_labeler._ask([row], "k")

        assert seen[0]["thinking"] == "disabled"

    def test_文案理解关思考(self, monkeypatch, tmp_path):
        seen = capture_ask(monkeypatch, copy_reader,
                           {"units": [{"n": 1, "subject": "老师本人",
                                       "intent": "老师资历", "categories": ["痛点"],
                                       "reason": "自述经历"}]})
        windows = [CopyWindow(text="从事普拉提十多年")]

        copy_reader.read_windows("k", "asset_1", windows, make_project(),
                                 tmp_path / "copy_readings.json", needed=[True])

        assert seen[0]["thinking"] == "disabled"

    def test_配镜挑素材关思考(self, monkeypatch):
        seen = capture_ask(monkeypatch, choose,
                           {"picks": [{"n": 1, "why": "画面贴痛点"}]})
        chooser = choose.mimo_chooser("k", pairs=[])
        candidates = [MaterialProfile(asset_id="mat_1", group="痛点",
                                      summary="久坐的人揉肩颈", frames=90)]

        picks = chooser("腰疼得厉害", candidates, 1)

        assert [item.asset_id for item in picks] == ["mat_1"]
        assert seen[0]["thinking"] == "disabled"

    def test_OCR关思考但token上限不动(self, monkeypatch):
        seen = capture_ask(monkeypatch, script_reader,
                           {"captions": [{"n": 1, "text": "你好"}]})
        reader = script_reader.mimo_batch_reader("k")

        reader([b"frame"], [0.0])

        assert seen[0]["thinking"] == "disabled"
        assert seen[0]["max_tokens"] == script_reader.MAX_TOKENS == 2400


def fake_frames(monkeypatch) -> list:
    """不碰 ffmpeg：抽帧给假字节，顺手记下每次用了哪组帧位置。"""
    calls: list = []

    def frames(self, video, shot, fps, positions=classify.FRAME_POSITIONS, width=0):
        calls.append(list(positions))
        return [b"frame"] * len(positions)

    monkeypatch.setattr(classify.MiMoShotClassifier, "_frames", frames)
    return calls


def fake_ask(monkeypatch, answers: list, confirm: list | None = None) -> dict:
    main = iter(answers)
    second = iter(confirm or [])
    seen = {"main": 0, "confirm": 0, "thinking": []}

    def ask(frames, prompt, *, check=None, **kwargs):
        is_confirm = "只判断一件事" in prompt
        seen["confirm" if is_confirm else "main"] += 1
        seen["thinking"].append(kwargs.get("thinking"))
        try:
            data = next(second if is_confirm else main)
        except StopIteration:
            return None
        if data is None:
            return None
        if check is not None and not check(data):
            return None
        return data

    monkeypatch.setattr(classify, "ask_json", ask)
    return seen


class TestSecondOpinion:
    """讲话镜头的重复问：明确讲话一次就够，不干净才问第二次。"""

    def test_明确讲话只问一次(self, monkeypatch):
        calls = fake_frames(monkeypatch)
        seen = fake_ask(monkeypatch, [CLEAR_TALKING])

        verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

        assert verdict.kind == KIND_TALKING
        assert seen["main"] == 1
        assert calls == [list(classify.FRAME_POSITIONS)]
        assert set(seen["thinking"]) == {"disabled"}

    def test_证据不干净才要第二意见_第二意见是演示就改判(self, monkeypatch):
        fake_frames(monkeypatch)
        unclear = {"kind": KIND_TALKING, "scene": "看着像讲话",
                   "evidence": dict(UNCLEAR_EVIDENCE)}
        action = {"kind": KIND_ACTION, "scene": "演示动作",
                  "evidence": {**UNCLEAR_EVIDENCE, "demo_scene": True}}
        seen = fake_ask(monkeypatch, [unclear, action])

        verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

        assert seen["main"] == 2
        assert verdict.kind == KIND_ACTION

    def test_第二意见判不出动作就维持第一次(self, monkeypatch):
        fake_frames(monkeypatch)
        unclear = {"kind": KIND_TALKING, "scene": "看着像讲话",
                   "evidence": dict(UNCLEAR_EVIDENCE)}
        seen = fake_ask(monkeypatch, [unclear, CLEAR_TALKING])

        verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

        assert seen["main"] == 2
        assert verdict.kind == KIND_TALKING
        assert verdict.scene == "看着像讲话"

    def test_演示加嘴动不再走二次确认提示词(self, monkeypatch):
        """有人 + demo_scene=True 时 domain 规则本来就判换，不能再让一句话随机翻回讲话。"""
        fake_frames(monkeypatch)
        contradictory = {"kind": KIND_TALKING, "scene": "又在演示又在讲",
                         "evidence": {**CLEAR_EVIDENCE, "demo_scene": True}}
        seen = fake_ask(monkeypatch, [contradictory], [{"talking": False}])

        verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

        assert seen["confirm"] == 0
        assert verdict.evidence["demo_scene"] is True

    def test_没证据的讲话值得再问一次(self):
        """非严格兜底只拿到 kind（证据缺字段）时，再问一次要比直接保留好。"""
        assert classify._needs_second_opinion(
            ShotVerdict(kind=KIND_TALKING, evidence={})) is True

    def test_明确讲话不需要第二意见(self):
        verdict = ShotVerdict(kind=KIND_TALKING, evidence=dict(CLEAR_EVIDENCE))

        assert classify._clear_talking(verdict.evidence) is True
        assert classify._needs_second_opinion(verdict) is False
