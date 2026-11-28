"""自动检测空镜区间。

文档里这个模块的架构（TECH_DESIGN §5）是：
    切镜头 → 逐镜头打分 → 双阈值滞回 + 最小时长过滤 → 片头片尾保护 → 候选区间

检测出来的空镜区间还有一种情况要处理：短空镜（默认 < 1.2 秒）一闪而过，换素材
观众根本看不清。所以最后再加一步：能并进旁边的空镜段就并，并不了就丢掉（保留原片）。

**打分那一层换掉了**：原来设计的是"四路弱信号加权"，但 2026-09-23 拿
9 条真片子实测，四路信号完全没有区分能力（口播和空镜的背景动中位数
2.59 vs 1.56，范围几乎完全重合；单信号最好也只有召回 77% / 误报 77%）。
原因："对着镜头讲话"和"对着镜头做动作"在像素统计上长得一样，
这是**语义判断**，不是统计判断。

所以现在由多模态模型逐镜头判定，其余流程（滞回、过滤、保护）原样保留 ——
换判定方式不用改流程，这正是当初把它做成流程的原因。

判定和切镜头都由外面传进来（ShotDetector / VerdictProvider 两个接口），
所以这个文件是纯逻辑，能拿假数据单独测。
"""

from dataclasses import dataclass, field
from typing import Protocol

# 双阈值滞回（TECH_DESIGN §5.3）：上阈值进入空镜态，下阈值退出。
# 中间那段保持原状态 —— 边界处反复抖动比判错更让人烦。
HIGH = 0.65
LOW = 0.35

# 短于这个的候选直接丢掉：一闪而过的画面不值得剪
MIN_FRAMES = 8

# 片头保护帧数。2026-11-14 定案"从第 0 帧开始检测"，所以默认 0 = 不保护；
# 外置成配置只是为了让"整段落在保护期里就丢掉"的规则还能单独测（DetectionConfig）。
HEAD_FRAMES = 0

# 判定结果只有两种，用置信度表达"有多确定"
CONFIDENT = 0.95
UNSURE = 0.6

from ..limits import BROLL_FINE_MAX_SEC

# 一个空镜段最长 4 秒。长于这个的粗镜头要在内部二次细切 ——
# 用户实测：一个 7 秒的粗镜头里其实是好几个椅子动作，整段只换一条素材看不出剪辑。
MAX_BROLL_SEC = BROLL_FINE_MAX_SEC

# 短于这个秒数的空镜区间并入相邻空镜段；并不了就丢掉（保留原片，别一闪而过）。
SHORT_BROLL_SEC = 1.2

# 只在短空镜与邻段之间的空隙不超过这个秒数时才合并。
# 空隙大说明中间是口播，盖上去就把讲话盖掉了。
SHORT_BROLL_GAP_SEC = 0.5

# 一条片子最多处理多少个镜头。防呆用：万一镜头切碎了，别把 AI 调用打爆。
# 定义在 domain 是因为它跟"检测最多看多少个镜头"这个业务规则有关，跟切镜头实现无关。
MAX_SHOTS = 200

#: 一个镜头里模型给出的结构化证据字段。跟 infra/video/classify.py 的提示词一一对应。
#: 2026-11-22 起多两个裁决字段（talk_to_camera / full_body）：旧的六字段回答不再算
#: 完整证据 —— 缺字段就当这次没判稳，按保留处理（口播零误盖优先）。
EVIDENCE_FIELDS = ("person", "facing_camera", "mouth_moving", "body_moving",
                   "demo_scene", "talk_to_camera", "full_body", "watermark")

#: 裁决真正依赖的两个新字段。detector._decide 先看它们齐不齐：不齐（旧缓存/旧数据）
#: 一律按"没判稳 → 保留"，不再拿旧的"嘴动一票"去猜。
DECISION_FIELDS = ("talk_to_camera", "full_body")


class ShotDetector(Protocol):
    """把视频切成镜头。实现见 infra（PySceneDetect）。"""

    def detect(self, video: str, fps) -> list["Shot"]: ...


class VerdictProvider(Protocol):
    """看几张关键帧，判断这个镜头是不是空镜。

    它不需要知道时间轴、也不需要知道素材 —— 只看画面。

    返回 (置信度, 理由)：
      置信度 >= 0.65 判为空镜，<= 0.35 判为口播，中间表示拿不准
      （拿不准时保持上一个镜头的状态，见 detect_brolls）
    理由要说人话，将来要显示给剪辑师看（"为什么建议这里换"）。
    """

    def judge(self, video: str, shot: "Shot", fps) -> tuple[float, str]: ...


@dataclass(frozen=True)
class Shot:
    """一个镜头。半开区间 [start_frame, end_frame)。"""

    start_frame: int
    end_frame: int

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class BrollInterval:
    """建议换空镜的区间。

    confidence 取区间内各镜头的最低分 —— 整段的说服力由最弱的那一环决定。
    reasons 是 AI 给的理由，去重后留在界面上显示。
    """

    start_frame: int
    end_frame: int
    confidence: float
    shots: int
    reasons: list[str] = field(default_factory=list)

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class ShotVerdict:
    """模型对一个镜头的判断：类别 + 画面描述 + 理由 + 结构化证据。

    evidence 存的是**事实**（有没有人、正不正对镜头、嘴动没动、身体动没动、
    是不是演示场景、是不是正脸近景对镜讲、能不能看到全身），换不换由 domain
    的规则从这些事实合成，不在模型那边直接拍板 —— 2026-11-14 用户定：不能再让
    "走动/户外/剧情"这种一句话一票否决。
    """

    kind: str
    scene: str = ""
    reason: str = ""
    evidence: dict = field(default_factory=dict)


def evidence_of(raw) -> dict | None:
    """校验并归一化模型给的 evidence。

    所有字段必须齐全且都是布尔值，缺一个就当这次结构化判断不可用（返回 None），
    由调用方重问；重问也拿不到就按"没判稳 → 保留"。宁可多问一次，也别拿缺字段的
    证据去算"换不换"。
    """
    if not isinstance(raw, dict):
        return None

    values: dict = {}
    for name in EVIDENCE_FIELDS:
        value = raw.get(name)
        if not isinstance(value, bool):
            return None
        values[name] = value
    return values


@dataclass(frozen=True)
class DetectionConfig:
    """阈值全部外置（AGENTS.md §2.2：不许硬编码阈值）。

    这些字段和 `config/app.json` 的 `detection` 段一一对应，装配时整段传进来；
    检测流程里不许再出现写死的 4.0/32/5 之类的数。
    切镜头的两个阈值（cut_threshold/fine_threshold）由 infra 的检测器用，domain
    只是把它们一起carry 着，方便一份配置传到所有层。
    """

    high: float = HIGH
    low: float = LOW
    min_frames: int = MIN_FRAMES
    head_frames: int = HEAD_FRAMES
    #: 一个空镜段最长 4 秒。超过就在粗镜头内部二次细切（外置，别写死在检测里）
    max_broll_sec: float = MAX_BROLL_SEC
    #: 一条片子里最多给"细切出来的段"重新打标几次（每段一次模型调用）。
    #: 默认按镜头数上限；想省钱就调小（config/app.json 的 detection.max_relabel_shots）。
    max_relabel_shots: int = MAX_SHOTS
    #: 短于这个秒数的空镜区间试着并入相邻空镜段；并不了就丢掉（保留原片）
    short_broll_sec: float = SHORT_BROLL_SEC
    #: 只在短空镜与邻段之间的空隙不超过这个秒数时才合并（空隙大说明中间是口播）
    short_broll_gap_sec: float = SHORT_BROLL_GAP_SEC
    #: 一条片子最多分析多少个镜头（超过就只分析前 N 个，并给用户提醒）
    max_shots: int = MAX_SHOTS
    #: 粗切阈值。越低切得越碎；实测 32 能切到真硬切、不把主播晃一下当切镜
    cut_threshold: float = 32.0
    #: 粗切最短镜头帧数。太短的段并进前一段，避免 0-0、34-35 这种碎片
    min_shot_frames: int = 15
    #: 长空镜内部二次细切的低阈值（只在已判成空镜的长镜头里用）
    fine_threshold: float = 5.0
    #: 细切最短段帧数。动作之间的停顿本来就短，门槛高了会把两个动作粘成一段
    fine_min_shot_frames: int = 8
    #: 边界复核往两边各看多少帧；只在找到明显切点时才挪边界，找不到不动
    boundary_radius_frames: int = 3
    #: 边界复核的灰差峰门槛（0~255 的逐帧灰度平均绝对差）。低于它认为"没有切点"
    boundary_min_peak: float = 18.0


def detect_brolls(shots: list[Shot], verdicts: list[float], reasons: list[str],
                  config: DetectionConfig | None = None,
                  fps: float | None = None) -> list[BrollInterval]:
    """按镜头判定结果拼出候选区间。

    shots 和 verdicts 必须一一对应（切镜头的实现负责保证）。
    fps 只用来把短空镜的秒数阈值换算成帧数；不传按 30 算（老调用方都不传）。
    """
    settings = config or DetectionConfig()
    if len(shots) != len(verdicts):
        raise ValueError(
            f"镜头数（{len(shots)}）和判定数（{len(verdicts)}）对不上，"
            f"切镜头和判定必须一一对应"
        )

    marked = _apply_hysteresis(verdicts, settings)
    intervals = _to_intervals(shots, marked, verdicts, reasons, settings)
    return _merge_short_intervals(intervals, settings, fps or 30.0)


def _apply_hysteresis(verdicts: list[float], settings: DetectionConfig) -> list[bool]:
    """双阈值滞回：进入和退出用的是两个不同的门槛。

    拿不准的（夹在两个阈值中间）保持上一个镜头的状态 —— 避免边界的抖动。
    第一个镜头拿不准时按口播处理（保守：宁可不换，也别乱换）。
    """
    marked: list[bool] = []
    inside = False

    for score in verdicts:
        if score >= settings.high:
            inside = True
        elif score <= settings.low:
            inside = False
        marked.append(inside)
    return marked


def _to_intervals(shots: list[Shot], marked: list[bool], verdicts: list[float],
                  reasons: list[str], settings: DetectionConfig) -> list[BrollInterval]:
    intervals: list[BrollInterval] = []
    run: list[int] = []

    for index, is_broll in enumerate(marked):
        if is_broll:
            run.append(index)
            continue
        intervals += _flush(run, shots, verdicts, reasons, settings)
        run = []

    intervals += _flush(run, shots, verdicts, reasons, settings)
    return [item for item in intervals if item.frames >= settings.min_frames]


def _merge_short_intervals(intervals: list[BrollInterval], settings: DetectionConfig,
                           fps: float) -> list[BrollInterval]:
    """短空镜并入相邻空镜段；没邻居可并就丢掉（保留原片）。

    并哪边看空隙：空隙小的先并（空隙大说明中间是口播，盖上去会盖到讲话），
    一样大取左边。合并后超过 max_broll_sec 的不并 —— 拉满一条素材比不换更难看。
    """
    short_frames = round(settings.short_broll_sec * fps)
    gap_frames = round(settings.short_broll_gap_sec * fps)
    max_frames = round(settings.max_broll_sec * fps)
    kept: list[BrollInterval] = []

    index = 0
    while index < len(intervals):
        item = intervals[index]
        if item.frames >= short_frames:
            kept.append(item)
            index += 1
            continue

        left = kept[-1] if kept else None
        right = intervals[index + 1] if index + 1 < len(intervals) else None
        picked = _pick_side(item, left, right, gap_frames, max_frames)
        if picked is None:                       # 没有可并的邻居：短段丢弃，保留原片
            index += 1
            continue

        side, merged = picked
        if side == "left":
            kept[-1] = merged
            index += 1
            continue
        kept.append(merged)
        index += 2
    return kept


def _pick_side(item: BrollInterval, left: BrollInterval | None,
               right: BrollInterval | None, gap_frames: int,
               max_frames: int) -> tuple[str, BrollInterval] | None:
    """挑空隙更小的可并邻居；一样大选左边（两边都能并时别舍近求远）。"""
    options = []
    if left is not None:
        options.append((item.start_frame - left.end_frame, "left", left))
    if right is not None:
        options.append((right.start_frame - item.end_frame, "right", right))
    options.sort(key=lambda option: option[0])

    for gap, side, neighbor in options:
        if gap > gap_frames:
            break                                # 后面的空隙只会更大，不用再看
        merged = _join(item, neighbor, max_frames)
        if merged is not None:
            return side, merged
    return None


def _join(item: BrollInterval, neighbor: BrollInterval,
          max_frames: int) -> BrollInterval | None:
    """把两段连成一段（中间的空隙一起盖住）；合完超最长时长就不并。"""
    start = min(item.start_frame, neighbor.start_frame)
    end = max(item.end_frame, neighbor.end_frame)
    if end - start > max_frames:
        return None
    # 理由按时间顺序拼：界面上的"为什么换"要跟画面顺序对得上
    first, second = ((item, neighbor) if item.start_frame <= neighbor.start_frame
                     else (neighbor, item))
    return BrollInterval(
        start_frame=start,
        end_frame=end,
        confidence=max(item.confidence, neighbor.confidence),
        shots=item.shots + neighbor.shots,
        reasons=_unique(first.reasons + second.reasons),
    )


def _flush(run: list[int], shots: list[Shot], verdicts: list[float],
           reasons: list[str], settings: DetectionConfig) -> list[BrollInterval]:
    """把攒起来的一串空镜镜头合成一个区间。"""
    if not run:
        return []

    start = shots[run[0]].start_frame
    end = shots[run[-1]].end_frame
    kept = _trim_edges(start, end, settings)
    if kept is None:
        return []

    return [BrollInterval(
        start_frame=kept[0],
        end_frame=kept[1],
        confidence=round(min(verdicts[index] for index in run), 2),
        shots=len(run),
        reasons=_unique(reasons[index] for index in run),
    )]


def _trim_edges(start: int, end: int, settings: DetectionConfig) -> tuple[int, int] | None:
    """躲开片头。

    边界本来就是镜头切分点（人眼看着最自然的位置），所以不在这里动边界，
    只做一件事：整段落在片头保护期里的，丢掉。
    """
    if end <= settings.head_frames:
        return None
    return (start, end)


def _unique(texts) -> list[str]:
    """理由去重，保持顺序。同一个镜头里三帧问出来的理由常常一样。"""
    seen: list[str] = []
    for text in texts:
        if text and text not in seen:
            seen.append(text)
    return seen
