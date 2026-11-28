"""镜头分类（v9 结构化证据）：模型没判稳按保留；证据不干净才要第二意见。

2026-11-14 用户定：不再"判讲话就无条件再问一次"（那一步把对镜头讲话的 CTA
翻成了做动作、被空镜盖掉 3.64 秒）；只在证据互相打架时问，问不出来按保留。
2026-11-19 提速：连"第二意见"也只在证据不干净时问 —— 证据齐全的明确讲话
（person+facing+talk_to_camera 全 true、不是演示）只问一次，别白花时间。
2026-11-22（D2）：新增 talk_to_camera / full_body 两个字段；裁决从"嘴动一票"
改成"口播保护 + 演示可换"（见 domain 的 _decide）。旧六字段回答不再算完整证据。
"""

from server.domain.video import KIND_ACTION, KIND_TALKING, Shot
from server.domain.video.brolls import ShotVerdict, evidence_of
from server.domain.video.detector import KEEP_ON_FAILURE_SCENE
from server.infra.video import classify

SHOT = Shot(start_frame=0, end_frame=90)

EVIDENCE = {"person": True, "facing_camera": True, "mouth_moving": True,
            "body_moving": False, "demo_scene": False, "talk_to_camera": True,
            "full_body": False, "watermark": False}

VERDICT = {"kind": KIND_TALKING, "scene": "对镜头讲话", "reason": "在讲",
           "evidence": dict(EVIDENCE)}

#: 2026-11-22 之前的回答：只有老六字段，缺两个裁决字段。
OLD_EVIDENCE = {"person": True, "facing_camera": True, "mouth_moving": True,
                "body_moving": True, "demo_scene": True, "watermark": False}


def fake_frames(monkeypatch):
    """不碰 ffmpeg：抽帧给个假字节，顺便记下 fps 有没有传下去。"""
    calls: list[dict] = []
    monkeypatch.setattr(classify, "extract_frame",
                        lambda video, frame, **kwargs: calls.append(kwargs) or b"frame")
    return calls


def fake_ask(monkeypatch, answers: list, confirm: list | None = None):
    """假 ask_json：按提示词区分"主问题"和"二次确认"，并像真的一样执行 check。"""
    main = iter(answers)
    second = iter(confirm or [])
    seen: dict[str, int] = {"main": 0, "confirm": 0}

    def ask(frames, prompt, *, check=None, **kwargs):
        is_confirm = "只判断一件事" in prompt
        seen["confirm" if is_confirm else "main"] += 1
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


def test_模型没给回答就按保留处理(monkeypatch):
    fake_frames(monkeypatch)
    fake_ask(monkeypatch, [None])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert verdict.kind == KIND_TALKING
    assert verdict.scene == KEEP_ON_FAILURE_SCENE


def test_兜底标记从分类模块能拿到():
    """B 同学那边按这个常量透出/落盘，名字不能改名或挪丢。"""
    assert classify.KEEP_ON_FAILURE_SCENE == KEEP_ON_FAILURE_SCENE


def test_判出结构化证据就照常返回(monkeypatch):
    fake_frames(monkeypatch)
    fake_ask(monkeypatch, [VERDICT])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert isinstance(verdict, ShotVerdict)
    assert verdict.kind == KIND_TALKING
    assert verdict.scene == "对镜头讲话"
    assert verdict.evidence == EVIDENCE


def test_抽帧5张且会把fps传下去_才能走快速seek(monkeypatch):
    calls = fake_frames(monkeypatch)
    fake_ask(monkeypatch, [VERDICT])

    classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert len(classify.FRAME_POSITIONS) == 5
    # 证据齐全的明确讲话只问一次，不再多要一组第二意见的帧
    assert len(calls) == 5
    assert all(call.get("fps") == 30 for call in calls)


def test_证据不干净的讲话会再要一次第二意见_第二意见是演示就改判(monkeypatch):
    """模型偶尔把演示动作说成讲话（同一镜头两次结论不一样）。

    模型嘴上说"讲话"但 talk_to_camera=false、还留着身体动作：不干净，值得再问一句；
    明确讲话（talk_to_camera=true）不在此列。
    """
    fake_frames(monkeypatch)
    unclear = {"kind": KIND_TALKING, "scene": "看着像在讲话",
               "evidence": {**EVIDENCE, "body_moving": True, "talk_to_camera": False}}
    action = {"kind": KIND_ACTION, "scene": "演示动作",
              "evidence": {**EVIDENCE, "demo_scene": True, "body_moving": True,
                           "full_body": True, "talk_to_camera": False}}
    fake_ask(monkeypatch, [unclear, action])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert verdict.kind == KIND_ACTION
    assert verdict.scene == "演示动作"


def test_第二意见还是讲话就维持讲话(monkeypatch):
    fake_frames(monkeypatch)
    unclear = {"kind": KIND_TALKING, "scene": "看着像在讲话",
               "evidence": {**EVIDENCE, "body_moving": True, "talk_to_camera": False}}
    fake_ask(monkeypatch, [unclear, VERDICT])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert verdict.kind == KIND_TALKING


def test_第一次没判稳会用更靠中间的帧再问一次(monkeypatch):
    """转场把首尾帧弄花时，别直接按保留处理；换一组中间帧再试一次。"""
    calls: list[list[bytes]] = []

    def frames(self, video, shot, fps, positions=classify.FRAME_POSITIONS, width=0):
        calls.append(list(positions))
        return [b"frame"] * len(positions)

    monkeypatch.setattr(classify.MiMoShotClassifier, "_frames", frames)
    fake_ask(monkeypatch, [None, {"kind": KIND_ACTION, "scene": "集体瑜伽"}])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert verdict.kind == KIND_ACTION
    assert verdict.scene == "集体瑜伽"
    assert calls == [list(classify.FRAME_POSITIONS), list(classify.RETRY_POSITIONS)]


def test_第一次证据缺字段会换中间帧重问(monkeypatch):
    """结构化证据缺了字段就等于这次判断不可用，不能拿它去算换不换。"""
    calls: list[list[bytes]] = []

    def frames(self, video, shot, fps, positions=classify.FRAME_POSITIONS, width=0):
        calls.append(list(positions))
        return [b"frame"] * len(positions)

    monkeypatch.setattr(classify.MiMoShotClassifier, "_frames", frames)
    incomplete = {"kind": KIND_TALKING, "scene": "缺字段",
                  "evidence": {"person": True}}
    fake_ask(monkeypatch, [incomplete, VERDICT])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert verdict.evidence == EVIDENCE
    # 第一次缺证据换中间帧；这次拿到的是完整的明确讲话，不再要第二意见
    assert calls == [list(classify.FRAME_POSITIONS), list(classify.RETRY_POSITIONS)]


def test_演示加嘴动不二次确认_按演示证据判换(monkeypatch):
    """有人 + demo_scene=True 时 domain 规则判"换"，不再让一句话随机翻回讲话。"""
    fake_frames(monkeypatch)
    contradictory = {"kind": KIND_TALKING, "scene": "坐垫上讲话",
                     "evidence": {**EVIDENCE, "demo_scene": True,
                                  "talk_to_camera": False}}
    seen = fake_ask(monkeypatch, [contradictory], [{"talking": False}])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert seen["confirm"] == 0
    assert verdict.evidence["demo_scene"] is True
    from server.domain.video.detector import _decide
    score, kind, _ = _decide(verdict)
    assert score >= 0.65 and kind == KIND_ACTION


def test_证据不矛盾就不问二次确认(monkeypatch):
    fake_frames(monkeypatch)
    seen = fake_ask(monkeypatch, [VERDICT])

    classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    # 证据齐全的明确讲话：主问题只问一次，确认提示词一次都不问
    assert (seen["main"], seen["confirm"]) == (1, 0)


def test_动作证据不会被一句话翻成讲话(monkeypatch):
    fake_frames(monkeypatch)
    contradictory = {"kind": KIND_ACTION, "scene": "演示",
                     "evidence": {**EVIDENCE, "demo_scene": True,
                                  "body_moving": True, "full_body": True,
                                  "talk_to_camera": False}}
    seen = fake_ask(monkeypatch, [contradictory], [{"talking": True}])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert seen["confirm"] == 0
    assert verdict.kind == KIND_ACTION
    assert verdict.evidence["demo_scene"] is True


def test_演示证据二次确认没答上来不改变判定(monkeypatch):
    fake_frames(monkeypatch)
    contradictory = {"kind": KIND_TALKING, "scene": "说不清",
                     "evidence": {**EVIDENCE, "demo_scene": True,
                                  "talk_to_camera": False}}
    seen = fake_ask(monkeypatch, [contradictory], [None])

    verdict = classify.MiMoShotClassifier()("v.mp4", SHOT, 30)

    assert seen["confirm"] == 0
    assert verdict.evidence["demo_scene"] is True
    assert verdict.scene != KEEP_ON_FAILURE_SCENE


def test_旧六字段证据不算完整证据(monkeypatch):
    """2026-11-22 之前的回答缺 talk_to_camera/full_body：不能套新规则（按没判稳）。"""
    assert evidence_of(dict(OLD_EVIDENCE)) is None
    assert classify._verdict_ok({"kind": KIND_TALKING,
                                 "evidence": dict(OLD_EVIDENCE)}) is False
    assert classify._verdict_of({"kind": KIND_ACTION,
                                 "evidence": dict(OLD_EVIDENCE)}).evidence == {}


def test_默认不再人为歇_并发用不着(monkeypatch):
    """原来每镜头之间 sleep 0.7 秒；并发之后那是白等。"""
    assert classify.MiMoShotClassifier().sleep_sec == 0.0


def test_提示词v10带展示口径与正反例():
    """2026-11-22 D2 + d42 修复：口播保护靠 talk_to_camera，对镜/展示气质算 demo。"""
    assert int(classify.PROMPT_VERSION) >= 10
    assert "talk_to_camera" in classify.PROMPT
    assert "full_body" in classify.PROMPT
    for word in ("整理仪容", "气质", "穿搭", "前后对比", "对镜"):
        assert word in classify.PROMPT, f"提示词缺「{word}」的展示口径"
        assert word in classify.CONFIRM_PROMPT, f"二次确认提示词缺「{word}」"
    assert "边走边说" in classify.PROMPT
    assert "一律忽略" in classify.PROMPT
    assert "就回答 false" not in classify.CONFIRM_PROMPT
    assert "在演剧情" not in classify.CONFIRM_PROMPT
