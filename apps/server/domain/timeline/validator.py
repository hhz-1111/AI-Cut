"""时间轴合法性检查。

只管"结构上明显有问题"的事：区间越界、重叠、太短、素材没挂、字幕太密。
不管"需要看素材内容才知道"的事（比如素材有没有盖住原字幕区）——
那是 cover_validator 的活。

报错信息是给剪辑师看的，说人话。
"""

from dataclasses import dataclass, field

from ..limits import BROLL_MAX_SEC
from ..subtitle.provenance import ORIGINS
from .models import Timeline

SEVERITY_ERROR = "error"
SEVERITY_WARN = "warn"


@dataclass(frozen=True)
class ValidationConfig:
    """阈值全部外置。改这里不用改代码。"""

    min_broll_frames: int = 8
    min_subtitle_frames: int = 4
    max_subtitle_chars: int = 20
    max_chars_per_second: float = 12.0
    min_subtitle_gap_frames: int = 1
    #: 单条空镜最长（秒）。自动切段本该守住它；超了只提醒不拦（手动拖长是允许的）。
    #: 数只有一份：`domain/limits.py` 的 BROLL_MAX_SEC，配置 `broll_max_sec` 同口径。
    max_broll_sec: float = BROLL_MAX_SEC


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    message: str
    ref_id: str = ""

    @property
    def is_error(self) -> bool:
        return self.severity == SEVERITY_ERROR


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.is_error]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if not i.is_error]

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0

    def summary(self) -> str:
        if self.passed and not self.warnings:
            return "时间轴没问题"
        if self.passed:
            return f"有 {len(self.warnings)} 个提醒，不影响导出"
        return f"有 {len(self.errors)} 个错误必须先修，另有 {len(self.warnings)} 个提醒"


class TimelineValidator:
    def __init__(self, config: ValidationConfig | None = None):
        self.config = config or ValidationConfig()

    def validate(self, timeline: Timeline) -> ValidationResult:
        result = ValidationResult()
        self._check_basic(timeline, result)
        self._check_brolls(timeline, result)
        self._check_subtitles(timeline, result)
        return result

    def _check_basic(self, timeline: Timeline, result: ValidationResult) -> None:
        if timeline.duration_frames <= 0:
            result.issues.append(
                Issue(SEVERITY_ERROR, "EMPTY_TIMELINE", "视频时长为 0，没法渲染")
            )
        if timeline.fps <= 0:
            result.issues.append(
                Issue(SEVERITY_ERROR, "BAD_FPS", f"帧率不对：{timeline.fps}")
            )

    def _check_brolls(self, timeline: Timeline, result: ValidationResult) -> None:
        for index, broll in enumerate(timeline.brolls_sorted()):
            label = f"第 {index + 1} 个空镜"

            if broll.end_frame > timeline.duration_frames:
                result.issues.append(Issue(
                    SEVERITY_ERROR, "BROLL_OUT_OF_RANGE",
                    f"{label}（{broll.id}）超出了视频时长，请把结束时间往前提",
                    broll.id,
                ))
            if broll.frame_count < self.config.min_broll_frames:
                result.issues.append(Issue(
                    SEVERITY_ERROR, "BROLL_TOO_SHORT",
                    f"{label}（{broll.id}）只有 {broll.frame_count} 帧，"
                    f"太短了会一闪而过，至少要 {self.config.min_broll_frames} 帧",
                    broll.id,
                ))
            if self._too_long(broll, timeline):
                seconds = broll.frame_count / float(timeline.fps)
                result.issues.append(Issue(
                    SEVERITY_WARN, "BROLL_TOO_LONG",
                    f"{label}（{broll.id}）有 {seconds:.1f} 秒，超过单条 "
                    f"{self.config.max_broll_sec:g} 秒上限"
                    f"（自动切段不应该出现；手动拖长可以忽略这条提醒）",
                    broll.id,
                ))
            if not broll.has_asset():
                result.issues.append(Issue(
                    SEVERITY_ERROR, "BROLL_NO_ASSET",
                    f"{label}（{broll.id}）还没选素材",
                    broll.id,
                ))

        self._check_broll_overlap(timeline, result)

    def _too_long(self, broll, timeline) -> bool:
        if timeline.fps <= 0:
            return False
        return broll.frame_count / float(timeline.fps) > self.config.max_broll_sec

    def _check_broll_overlap(self, timeline: Timeline, result: ValidationResult) -> None:
        ordered = timeline.brolls_sorted()
        for left, right in zip(ordered, ordered[1:]):
            if not left.overlaps(right):
                continue
            overlap = left.end_frame - right.start_frame
            result.issues.append(Issue(
                SEVERITY_ERROR, "BROLL_OVERLAP",
                f"空镜 {left.id} 和 {right.id} 压在一起了，重叠 {overlap} 帧",
                left.id,
            ))

    def _check_subtitles(self, timeline: Timeline, result: ValidationResult) -> None:
        lines = timeline.subtitles.get("lines", [])
        for index, raw in enumerate(lines):
            label = f"第 {index + 1} 条字幕"
            start = int(raw.get("start_frame", 0))
            end = int(raw.get("end_frame", 0))
            text = str(raw.get("text", ""))
            sub_id = str(raw.get("id", f"#{index + 1}"))

            if start >= end:
                result.issues.append(Issue(
                    SEVERITY_ERROR, "SUB_BAD_RANGE",
                    f"{label}的起止时间不对", sub_id,
                ))
                continue
            if end > timeline.duration_frames:
                result.issues.append(Issue(
                    SEVERITY_ERROR, "SUB_OUT_OF_RANGE",
                    f"{label}超出了视频时长", sub_id,
                ))
            if end - start < self.config.min_subtitle_frames:
                result.issues.append(Issue(
                    SEVERITY_WARN, "SUB_TOO_BRIEF",
                    f"{label}「{text}」只显示 {end - start} 帧，观众可能看不清",
                    sub_id,
                ))
            self._check_subtitle_speed(timeline, raw, label, text, sub_id, result)
            self._check_subtitle_origin(raw, label, sub_id, result)

    def _check_subtitle_origin(self, raw: dict, label: str, sub_id: str,
                               result: ValidationResult) -> None:
        """来源字段只做格式校验（旧数据没有就跳过）；枚举写错要让人看得懂。"""
        origin = raw.get("origin")
        if origin is not None and str(origin) not in ORIGINS:
            result.issues.append(Issue(
                SEVERITY_ERROR, "SUB_BAD_ORIGIN",
                f"{label}的来源标记看不懂：{origin!r}；只能是 {'、'.join(ORIGINS)} 之一",
                sub_id,
            ))
        source = raw.get("source")
        if source is not None and not isinstance(source, (dict, str)):
            result.issues.append(Issue(
                SEVERITY_ERROR, "SUB_BAD_SOURCE",
                f"{label}的来源信息格式不对（应该是一个对象）", sub_id,
            ))

    def _check_subtitle_speed(
        self, timeline: Timeline, raw: dict, label: str, text: str,
        sub_id: str, result: ValidationResult,
    ) -> None:
        char_count = len(text)
        if char_count > self.config.max_subtitle_chars:
            result.issues.append(Issue(
                SEVERITY_WARN, "SUB_TOO_LONG",
                f"{label}有 {char_count} 个字，一行放不下，建议拆成两条",
                sub_id,
            ))

        frames = int(raw.get("end_frame", 0)) - int(raw.get("start_frame", 0))
        if frames <= 0 or timeline.fps <= 0 or char_count == 0:
            return

        chars_per_second = char_count / (frames / float(timeline.fps))
        if chars_per_second > self.config.max_chars_per_second:
            result.issues.append(Issue(
                SEVERITY_WARN, "SUB_TOO_FAST",
                f"{label}「{text}」读得太快（每秒 {chars_per_second:.0f} 个字），"
                f"建议加长时间或精简文字",
                sub_id,
            ))
