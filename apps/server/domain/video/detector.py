"""检测编排：一条片子进去，建议换的空镜区间出来。

这是"自动换空镜"的入口。步骤：

    ① 从片头开始切镜头
    ② 逐镜头问 AI：这个镜头里主播在做什么（模型回结构化证据）
    ③ 证据按规则合成"换/不换"的连续分，双阈值滞回拼成区间

为什么逐镜头判的是"在做什么"而不是"有没有主播"：
**空镜里也可能有主播在做动作**（教学演示），认人会把它误判成口播（用户指出）。

为什么不让模型直接回"换/不换"：2026-11-14 用户定的是"口播零误盖"。
模型只给事实（有没有人/正不正对镜头/嘴动没动/是不是演示），换不换由这里的规则
算 —— 走动/户外不再一票否决（边走边说、自拍边走边说该保留），规则可解释、可调。

边界复核（`boundaries.refine_boundaries`）不在这里做：它是检测之后的独立一步，
由调用方拿着区间再跑（见 api/matching_pipeline.py），检测器本身保持纯"逐镜头判"。

副作用（跑 ffmpeg、调 AI）都在传进来的东西里，所以这里能用假的单独测：
  · detect_shots —— 切镜头（infra 的 PySceneDetect）
  · classify     —— 判一个镜头（infra 的多模态调用，返回 ShotVerdict）
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import time
from typing import Callable, Protocol

from .brolls import (DECISION_FIELDS, MAX_SHOTS, BrollInterval, DetectionConfig,
                     Shot, ShotVerdict, detect_brolls)
from .long_brolls import split_long_brolls

# 判定的三类。跟 AI 提示词里的三类一一对应
KIND_TALKING = "讲话"
KIND_ACTION = "做动作"
KIND_OTHER = "其他"

#: 模型没判稳时写进 scene 的那句话。**不是第四类**，是"这次判断不算数"：
#: 这一镜按讲话（保留）处理，别拿一段没把握的判断去盖原片。
#: 定义在 domain 是因为检测这边要数它；infra 的 classify.py 转手导出给别的层用。
KEEP_ON_FAILURE_SCENE = "模型没判稳，按保留处理"

# 判成"讲话"的算保留，其余都算该换
KEEP_KINDS = (KIND_TALKING,)

#: 同时问几个镜头。一次模型调用要十几秒，串行问 17 个镜头就是四分多钟；
#: 4 路并发后大约只剩四分之一（再高平台限流会开始报 429）。
CLASSIFY_WORKERS = 4

# 证据 → 连续分的三档。落在 high(0.65) 以上换、low(0.35) 以下不换，
# 中间那档交给滞回"保持上一镜头状态"，不再是非黑即白的两档。
SCORE_KEEP = 0.1      # 明确的"对镜头讲" → 保留
SCORE_REPLACE = 0.85  # 明确的演示/展示/无人物 → 换
SCORE_UNCLEAR = 0.5   # 事实不足以判断 → 让滞回决定（第一镜默认保留）


class ShotDetector(Protocol):
    """把整条片子切成镜头。"""

    def __call__(self, video: str, start_frame: int, end_frame: int,
                 fps) -> list[Shot]: ...


class ShotClassifier(Protocol):
    """判一个镜头里主播在做什么，返回结构化判断（含证据）。"""

    def __call__(self, video: str, shot: Shot, fps) -> ShotVerdict: ...


@dataclass(frozen=True)
class DetectionResult:
    """一条片子检测完的结果。

    shots/kinds/scenes 跟判定时一一对应：分镜表要按原片镜头边界切开，
    所以不能只留合并后的结构，得把逐镜头信息带出去。
    """

    total_frames: int
    total_shots: int
    talking_shots: int
    replaceable: list[BrollInterval] = field(default_factory=list)
    shots: tuple[Shot, ...] = ()
    kinds: tuple[str, ...] = ()
    scenes: tuple[str, ...] = ()
    #: 要告诉用户的话（比如"有 N 个镜头模型没判稳，已按保留处理"）。
    #: 落盘和界面透出由 api 层负责；这里只负责统计。
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "total_frames": self.total_frames,
            "replaceable": [_interval_dict(item) for item in self.replaceable],
            "total_shots": self.total_shots,
            "talking_shots": self.talking_shots,
        }


def _interval_dict(item: BrollInterval) -> dict:
    return {"start_frame": item.start_frame, "end_frame": item.end_frame,
            "confidence": item.confidence, "shots": item.shots,
            "reasons": item.reasons}


@dataclass(frozen=True)
class DetectionLayout:
    """本地切完镜头的结果：从片头切出来的镜头边界（还没问模型）。

    单独拆出来是为了让调用方能"切完镜头就先干别的"（比如同时去读画面字幕），
    不用等逐镜头分类跑完。
    """

    total_frames: int
    shots: tuple[Shot, ...] = ()
    found_shots: int = 0


def detect_layout(video: str, total_frames: int, fps,
                  detect_shots: ShotDetector,
                  max_shots: int = MAX_SHOTS) -> DetectionLayout:
    """只跑本地那一步：从片头开始粗切镜头。不调模型。"""
    shots = detect_shots(video, 0, total_frames, fps)
    return DetectionLayout(total_frames=total_frames,
                           shots=tuple(shots[:max_shots]), found_shots=len(shots))


def finish_detection(video: str, fps, layout: DetectionLayout,
                     classify: ShotClassifier,
                     config: DetectionConfig | None = None,
                     on_shot: Callable[[int, int], None] | None = None,
                     detect_fine_shots: ShotDetector | None = None
                     ) -> DetectionResult:
    """逐镜头问模型 + 细切 + 拼结果。模型那一段是整个检测里最慢的。

    细切出来的段会用同一个分类器再问一次（scene 要各段自己的，见 3.3），
    次数受 `settings.max_relabel_shots` 限制 —— 补标是额外花钱的模型调用。
    """
    settings = config or DetectionConfig()
    shots = list(layout.shots)
    verdicts = _classify_all(video, shots, fps, classify, on_shot)
    scores, kinds, scenes = _decide_all(verdicts)
    # 统计要在细切之前数：一个没判稳的长镜头细切后会变成好几段，
    # 按细切后数会把一个镜头说成三个。
    warnings = (_unsteady_warning(verdicts)
                + _cap_warning(shots, layout.found_shots))
    if detect_fine_shots is not None:
        shots, kinds, scenes, scores = split_long_brolls(
            video, fps, shots, kinds, scenes, scores, detect_fine_shots,
            KEEP_KINDS, settings, describe_piece=_piece_describer(classify))

    replaceable = _inside_total(shots, scores, scenes, settings,
                                layout.total_frames, fps)
    return _result_of(shots, kinds, scenes, layout.total_frames, replaceable, warnings)


def _piece_describer(classify: ShotClassifier):
    """把现有分类器包成"细切段重新打标"：判完仍走同一套 _decide 规则。

    复用同一条 classify 调用链（不另造模型调用）；每段只问一次，次数由
    split_long_brolls 的预算控制。
    """
    def describe(video: str, shot: Shot, fps) -> tuple[str, str, float]:
        score, kind, scene = _decide(classify(video, shot, fps))
        return kind, scene, score

    return describe


def detect_broll_segments(video: str, total_frames: int, fps,
                          detect_shots: ShotDetector,
                          classify: ShotClassifier,
                          config: DetectionConfig | None = None,
                          on_shot: Callable[[int, int], None] | None = None,
                          detect_fine_shots: ShotDetector | None = None
                          ) -> DetectionResult:
    """检测一条片子（本地切镜头 + 逐镜头问模型，一步到位）。

    on_shot(done, total) 是进度回调：逐镜头判模型很慢，接口要能显示进度。
    detect_fine_shots 是低阈值切镜头：只在被判成空镜的长镜头内部再用它切一次，
    让一个粗镜头里的多个动作各自成段（不传就不细切）。

    需要"切完镜头先别等模型"（比如同时读字幕）时，用 detect_layout +
    finish_detection 两个半步，别在这里加参数。
    """
    layout = detect_layout(video, total_frames, fps, detect_shots)
    return finish_detection(video, fps, layout, classify, config, on_shot,
                            detect_fine_shots)


def _inside_total(shots: list[Shot], scores: list[float], scenes: list[str],
                  settings: DetectionConfig,
                  total_frames: int, fps: float) -> list[BrollInterval]:
    """只留完整落在片长以内的区间（越界的那段渲染时会去读不存在的帧）。

    fps 要一路传给区间合并：短空镜的秒数阈值得换算成帧数。
    """
    return [item for item in _merge(shots, scores, scenes, settings, fps)
            if item.end_frame <= total_frames]


def _result_of(shots: list[Shot], kinds: list[str], scenes: list[str],
               total_frames: int, replaceable: list[BrollInterval],
               warnings: tuple[str, ...]) -> DetectionResult:
    return DetectionResult(
        total_frames=total_frames,
        total_shots=len(shots),
        talking_shots=sum(1 for kind in kinds if kind in KEEP_KINDS),
        replaceable=replaceable,
        shots=tuple(shots),
        kinds=tuple(kinds),
        scenes=tuple(scenes),
        warnings=warnings,
    )


def _unsteady_warning(verdicts: list[ShotVerdict]) -> tuple[str, ...]:
    """数一数有几个镜头是模型没判稳、被当成保留处理的。"""
    count = sum(1 for verdict in verdicts
                if verdict.scene == KEEP_ON_FAILURE_SCENE)
    if not count:
        return ()
    return (f"有 {count} 个镜头模型没判稳，已按保留处理（没有换）",)


def _cap_warning(shots: list[Shot], found: int) -> tuple[str, ...]:
    """镜头超过上限时明说：后面的镜头根本没分析，不是"不用换"。

    之前是静默截断，长视频后半段一段都不换，用户会以为算法失灵。
    上限本身由 detect_layout（切镜头那一步）执行，这里只负责报数。
    """
    if found <= len(shots):
        return ()
    return (f"这条片子有 {found} 个镜头，超过处理上限 {len(shots)}，"
            f"只分析了前 {len(shots)} 个（后面的没换）",)


def _classify_all(video: str, shots: list[Shot], fps,
                  classify: ShotClassifier,
                  on_shot: Callable[[int, int], None] | None = None
                  ) -> list[ShotVerdict]:
    """并发判每个镜头，但结果仍按镜头顺序放好。

    on_shot 按"第几个算完"回调 —— 4 路并发时完成顺序跟镜头顺序不一定一样，
    进度条只关心还剩几个。任何一路报错都往上抛（别把半个结果当结果用）。
    """
    if not shots:
        return []

    verdicts: list[ShotVerdict] = [ShotVerdict(kind=KIND_TALKING)] * len(shots)
    with ThreadPoolExecutor(max_workers=CLASSIFY_WORKERS) as pool:
        futures = [pool.submit(classify, video, shot, fps) for shot in shots]
        positions = {future: index for index, future in enumerate(futures)}
        for done, future in enumerate(as_completed(futures), start=1):
            verdicts[positions[future]] = future.result()
            _notify(on_shot, done, len(shots))
    return _retry_unsteady(video, shots, fps, classify, verdicts)


def _retry_unsteady(video: str, shots: list[Shot], fps,
                    classify: ShotClassifier,
                    verdicts: list[ShotVerdict]) -> list[ShotVerdict]:
    """并发跑完仍有"没判稳"的，串行补一次。

    实测模型在多路并发下会偶发空回（同一镜头单跑又能答对）。并发阶段失败
    就按保留处理，但那样会整段漏换；这里等两秒再串行补问一次，成本只落在
    失败的镜头上。
    """
    failed = [index for index, verdict in enumerate(verdicts)
              if verdict.scene == KEEP_ON_FAILURE_SCENE]
    if not failed:
        return verdicts
    time.sleep(2.0)
    for index in failed:
        try:
            verdicts[index] = classify(video, shots[index], fps)
        except Exception:  # noqa: BLE001 —— 补问是尽力而为，失败就保留原判断
            continue
    return verdicts


def _notify(on_shot: Callable[[int, int], None] | None, done: int, total: int) -> None:
    if on_shot is not None:
        on_shot(done, total)


def _decide_all(verdicts: list[ShotVerdict]
                ) -> tuple[list[float], list[str], list[str]]:
    """逐镜头把证据合成 (分数, 类别, 画面描述)。"""
    decided = [_decide(verdict) for verdict in verdicts]
    return ([item[0] for item in decided], [item[1] for item in decided],
            [item[2] for item in decided])


def _decide(verdict: ShotVerdict) -> tuple[float, str, str]:
    """结构化证据 → (连续分, 类别, 画面描述)。

    2026-11-22 用户拍板 D2（口播保护 + 演示可换）：
      1. 没判稳 / 证据缺失（含旧数据没有新字段）→ 保留
      2. 没有主要人物 → 换（空镜/素材/文字卡）
      3. talk_to_camera（正脸近景对镜讲）→ 保留（最高优先）
         例外见 _talked：对镜展示气质/身材/穿搭的镜头即使被填成 talk 也换
      4. demo_scene（演示动作/展示身材）→ 换（哪怕嘴在动）
      5. full_body 且 body_moving（全身 + 身体在动）→ 换
      6. 其余 → 拿不准（滞回）；明显不是口播的按保留
    为什么先看新字段齐不齐：旧判类缓存只有老六字段，拿它们套新规则只能靠"嘴动"猜，
    会重新引入 2026-11-20 审计里的漏镜；缺字段一律当没判稳 → 保留，宁少换不误盖。
    """
    scene = verdict.scene
    if scene == KEEP_ON_FAILURE_SCENE:
        return SCORE_KEEP, KIND_TALKING, scene
    evidence = verdict.evidence or {}
    kind = verdict.kind if verdict.kind in (KIND_TALKING, KIND_ACTION, KIND_OTHER) \
        else KIND_TALKING
    if not _has_decision_fields(evidence):
        return SCORE_KEEP, KIND_TALKING, scene

    person = bool(evidence.get("person"))
    talk = bool(evidence.get("talk_to_camera"))
    demo = bool(evidence.get("demo_scene"))
    full_body = bool(evidence.get("full_body"))
    body = bool(evidence.get("body_moving"))
    facing = bool(evidence.get("facing_camera"))
    if not person:
        return SCORE_REPLACE, KIND_OTHER, scene
    if talk:
        return _talked(evidence, scene)
    if demo:
        return SCORE_REPLACE, KIND_ACTION, scene
    if full_body and body:
        return SCORE_REPLACE, KIND_ACTION, scene
    if facing and not body:
        return SCORE_UNCLEAR, kind, scene
    return SCORE_KEEP, KIND_TALKING, scene


#: scene 里出现这些词 = 画面重点是"给人看"的展示（d42：对镜整理仪容/展示气质）。
_SHOW_OFF_WORDS = ("对镜", "照镜", "镜子", "整理仪容", "整理妆容", "打扮", "穿搭",
                   "换装", "前后对比", "展示身材", "展示气质", "展示体态", "摆拍", "走位")
#: 明确在讲知识/课程时不能按展示换：老师正脸口播被误换成空镜，比漏一条更糟。
_EXPLAIN_WORDS = ("知识", "原理", "干货", "步骤", "动作要领", "怎么练", "教学",
                  "课程", "价格", "优惠", "报名", "私信", "链接", "答疑", "科普")
#: "展示" + 这些属性也算展示（覆盖"展示气质/气质展示"两种语序）。
_SHOW_ATTRIBUTES = ("气质", "身材", "体态", "穿搭", "状态", "身型", "仪容", "线条")


def _talked(evidence: dict, scene: str) -> tuple[float, str, str]:
    """talk_to_camera=true 时：真讲课保留；对镜/展示类画面（哪怕嘴在动）仍可换。"""
    if not evidence.get("demo_scene") and _shows_off(scene):
        return SCORE_REPLACE, KIND_ACTION, scene
    return SCORE_KEEP, KIND_TALKING, scene


def _shows_off(scene: str) -> bool:
    """scene 明确是"给人看的展示"（对镜/气质/身材/穿搭/前后对比），不是讲知识。"""
    text = str(scene or "")
    if any(word in text for word in _EXPLAIN_WORDS):
        return False
    # "对镜头"是"对着镜头讲"，不是"对镜（子）"；先摘掉它，别让子串误命中展示词。
    text = text.replace("对镜头", "")
    if any(word in text for word in _SHOW_OFF_WORDS):
        return True
    return "展示" in text and any(word in text for word in _SHOW_ATTRIBUTES)


def _has_decision_fields(evidence: dict) -> bool:
    """裁决要用的新字段齐不齐；旧数据缺字段就不猜（按没判稳 → 保留）。"""
    return bool(evidence) and all(
        isinstance(evidence.get(name), bool) for name in DECISION_FIELDS)


def _merge(shots: list[Shot], scores: list[float], scenes: list[str],
           config: DetectionConfig | None, fps: float) -> list[BrollInterval]:
    """按连续分合并区间：双阈值滞回的中间档现在真的会出现（拿不准的镜头）。"""
    return detect_brolls(shots, scores, scenes, config, fps)
