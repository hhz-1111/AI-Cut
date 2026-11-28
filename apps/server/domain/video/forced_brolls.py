"""文案强制换镜：文案已经点名要换的段，不能因为"画面像口播"就被检测保留。

为什么单独一层：检测只看画面（口播零误盖优先），文案规则（助教/体系卖点）原来只
作用在**已经 replaceable** 的段上 —— 检测没放行的段，文案规则根本没机会跑
（工程3：308-380「这个由我开创的普拉提体系」、977-1063「有助教老师一对一的」）。
所以这一层放在检测之后、切 unit 之前，用文案命中 + 检测画面证据补出 forced_spans。

命中点 → 强制段：先在字幕行/相邻两行里找关键词，再把命中行**扩到覆盖它的原片
镜头**（工程3 的 977-1063 是一个镜头、308-380 也是一个镜头）。不直接按"连续字幕"
拼整片 —— 整片字幕通常是首尾相接的，拼起来会把 CTA 一起卷进来。

用户 2026-11-23 口径：
  · 文案含「助教」→ 强制换，硬指定到名字含"助教"的分类；
  · 体系/课程介绍卖点：纯老师近景口播（talk_to_camera 且 !demo 且 !full_body）不强制；
    非纯口播（比如 full_body=true 带学员的教学画面）→ 强制换，按"带学员"类配；
  · CTA（领取/不限年龄/报名）不在这两条里，不许误换。
"""

from dataclasses import dataclass, replace

from .brolls import BrollInterval
from .style import StyleUnit

ASSISTANT_WORD = "助教"
#: 体系/课程介绍类卖点词。故意收窄：0-130 有「先把这套课程名额」，但那不是卖点介绍，
#: 不能因为出现"课程"就换；「课程介绍」必须两个字同时出现。
SYSTEM_WORDS = ("体系",)
#: 没有逐镜头 evidence 时的画面兜底：scene 里出现这些词 = 不是"纯老师近景口播"。
NON_PURE_SCENE_WORDS = ("学员", "带练", "带教", "教室", "多人", "两名", "几名",
                        "跟练", "一对一", "舞台", "大课", "户外")


@dataclass(frozen=True)
class ForcedSpan:
    """文案点名要换的一段：起止、人话原因、硬分类 / 允许的两类。"""

    start_frame: int
    end_frame: int
    reason: str = ""
    required_category: str = ""
    #: 体系卖点不锁死一个类：带学员/多宫格都算对，检索在两类里软选。
    candidate_categories: tuple[str, ...] = ()


@dataclass(frozen=True)
class ForceOutcome:
    """强制换镜结果：要补的段、切段边界、并入后的原片空镜区间。"""

    spans: tuple[ForcedSpan, ...] = ()
    cut_frames: tuple[int, ...] = ()
    replaceable: tuple[BrollInterval, ...] = ()


def force_brolls(detection, captions, project, evidence_of=None) -> ForceOutcome:
    """对文案做"助教/体系卖点"检查，产出强制换镜段。

    evidence_of(shot) -> (kind, evidence) 由调用方提供；拿不到时用检测的 kind/scene
    兜底判断"是不是纯老师口播"（不新增任何视觉模型调用）。
    """
    if detection is None or not getattr(detection, "shots", None):
        return ForceOutcome(replaceable=tuple(getattr(detection, "replaceable", ()) or ()))
    kind_by_start = {shot.start_frame: kind
                     for shot, kind in zip(detection.shots, detection.kinds)}
    scene_by_start = {shot.start_frame: scene
                      for shot, scene in zip(detection.shots, detection.scenes)}
    spans: list[ForcedSpan] = []
    for hit_start, hit_end, kind, reason in _hits(captions):
        shots = [shot for shot in detection.shots
                 if shot.end_frame > hit_start and shot.start_frame < hit_end]
        if not shots:
            continue  # 文案落在没有被检测切成镜头的位置：不猜，宁可不动
        start, end = shots[0].start_frame, shots[-1].end_frame
        if kind == "assistant":
            spans.append(ForcedSpan(start, end, reason,
                                    _category_with(project, ASSISTANT_WORD)))
        elif not _pure_teacher(shots, kind_by_start, scene_by_start, evidence_of):
            spans.append(ForcedSpan(start, end, reason,
                                    candidate_categories=_system_categories(project)))
    spans = _dedupe(spans)
    cut_frames = tuple(sorted({span.start_frame for span in spans}
                              | {span.end_frame for span in spans}))
    return ForceOutcome(spans=tuple(spans), cut_frames=cut_frames,
                        replaceable=tuple(_with_forced(detection.replaceable, spans)))


def apply_forced(detection, outcome: ForceOutcome) -> object:
    """把强制段并回检测结果（只改 replaceable，不动 shots/kinds/scenes）。"""
    return replace(detection, replaceable=list(outcome.replaceable))


def mark_required(units: list[StyleUnit], spans) -> list[StyleUnit]:
    """把强制段的硬分类/允许两类贴到对应 unit 上（检索据此收窄候选池）。"""
    marked: list[StyleUnit] = []
    for unit in units:
        span = next((item for item in spans
                     if item.start_frame <= unit.start_frame
                     and unit.end_frame <= item.end_frame), None)
        if span is not None and span.required_category:
            marked.append(replace(unit, strategy=span.required_category,
                                  required_category=span.required_category))
        elif span is not None and span.candidate_categories:
            marked.append(replace(unit, strategy=span.candidate_categories[0],
                                  candidate_categories=span.candidate_categories))
        else:
            marked.append(unit)
    return marked


def forced_warnings(outcome: ForceOutcome) -> tuple[str, ...]:
    """给计划补的提示：哪几段是文案强制换的、硬配/软选哪个类。"""
    notes = []
    for span in outcome.spans:
        if span.required_category:
            target = f"（必须配「{span.required_category}」）"
        elif span.candidate_categories:
            target = f"（在「{'」/「'.join(span.candidate_categories)}」两类里软选）"
        else:
            target = ""
        notes.append(f"文案强制换镜 {span.start_frame}-{span.end_frame}："
                     f"{span.reason}{target}")
    return tuple(notes)


def _hits(captions) -> list[tuple[int, int, str, str]]:
    """逐条上屏找助教/体系卖点，返回命中行（后面再扩到覆盖它的镜头）。

    为什么不把相邻字幕拼成整句再匹配：整片字幕通常首尾相接，拼起来会把 CTA 一起
    卷进来；工程3 的「308-348 + 348-380」「977-1028 + 1028-1063」都是**同一个镜头
    里的两行字**，按命中行扩到覆盖镜头就正好是整句（见 force_brolls）。
    """
    hits: list[tuple[int, int, str, str]] = []
    for caption in sorted(captions, key=lambda item: int(item.start_frame)):
        text = str(getattr(caption, "text", "") or "").strip()
        if text:
            hits += _hits_of(int(caption.start_frame), int(caption.end_frame), text)
    return hits


def _hits_of(start: int, end: int, text: str) -> list[tuple[int, int, str, str]]:
    if ASSISTANT_WORD in text:
        return [(start, end, "assistant", "文案含「助教」：强制换镜")]
    if _system_offer(text):
        return [(start, end, "system", "体系/课程卖点：强制换镜")]
    return []


def _pure_teacher(shots, kind_by_start, scene_by_start, evidence_of) -> bool:
    """所有重叠镜头都是"正脸近景对镜讲、没在演示"才算纯老师口播。"""
    for shot in shots:
        told = evidence_of(shot) if evidence_of is not None else None
        if told is not None:
            kind, evidence = told
            if not (kind == "讲话" and evidence.get("talk_to_camera")
                    and not evidence.get("demo_scene")
                    and not evidence.get("full_body")):
                return False
            continue
        # 没有逐镜头证据：用检测结果兜底。scene 里带"学员/教室"这类词就不是纯老师口播。
        if kind_by_start.get(shot.start_frame) != "讲话":
            return False
        scene = str(scene_by_start.get(shot.start_frame, ""))
        if any(word in scene for word in NON_PURE_SCENE_WORDS):
            return False
    return bool(shots)


def _system_offer(text: str) -> bool:
    """是不是"体系/课程介绍"卖点（不是所有带课程两个字的句子）。"""
    return any(word in text for word in SYSTEM_WORDS) or (
        "课程" in text and "介绍" in text)


def _category_with(project, word: str) -> str:
    for path in getattr(project, "category_paths", ()) or ():
        if word in str(path):
            return str(path)
    return ""


def _system_categories(project) -> tuple[str, ...]:
    """体系卖点的目标类：带学员练习 / 多宫格空镜（两类都算对，软选）；没有就退老师类。"""
    wanted = []
    for path in getattr(project, "category_paths", ()) or ():
        name = str(path)
        if "带学员" in name or "多宫格" in name:
            wanted.append(name)
    if wanted:
        return tuple(wanted)
    return tuple(str(name) for name in (getattr(project, "teacher_categories", ()) or ()))


def _dedupe(spans: list[ForcedSpan]) -> list[ForcedSpan]:
    """重叠的强制段合并；硬分类/允许类取并集，原因保留先到的。"""
    merged: list[ForcedSpan] = []
    for span in sorted(spans, key=lambda item: item.start_frame):
        if merged and span.start_frame <= merged[-1].end_frame:
            last = merged[-1]
            candidates = tuple(dict.fromkeys(last.candidate_categories
                                             + span.candidate_categories))
            merged[-1] = ForcedSpan(last.start_frame, max(last.end_frame, span.end_frame),
                                    last.reason,
                                    last.required_category or span.required_category,
                                    candidates)
            continue
        merged.append(span)
    return merged


def _with_forced(intervals, spans: list[ForcedSpan]) -> list[BrollInterval]:
    """原片空镜区间 + 强制段取并集，再按强制段起止切开（切段/配镜都在这断）。"""
    raw = [(int(item.start_frame), int(item.end_frame)) for item in intervals]
    raw += [(span.start_frame, span.end_frame) for span in spans]
    cuts = sorted({span.start_frame for span in spans}
                  | {span.end_frame for span in spans})
    result: list[BrollInterval] = []
    for start, end in _merge(raw):
        bounds = [start] + [frame for frame in cuts if start < frame < end] + [end]
        for left, right in zip(bounds, bounds[1:]):
            result.append(BrollInterval(start_frame=left, end_frame=right,
                                        confidence=1.0, shots=1))
    return result


def _merge(ranges) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(ranges):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]
