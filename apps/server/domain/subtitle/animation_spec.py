"""字幕动画的规格：用哪个预设、多长、怎么夹进一行里。

这里只有"数据 + 校验 + 换算"，**不生成 ASS 标签**（见 `animation_tags.py`），
也**不读预设表**（见 `animation_presets.py`）—— 单测不用碰文件。

时长口径对齐剪映（用户实测：一行 3 秒，动画最长就是 3 秒、最短 0 秒）：
**上限 = 这一行自己的帧数，下限 = 0**（0 帧 = 选了预设但不播动画）。
不再"给字幕留几帧完整显示"，也不再受预设/全局的秒数上限限制。

时长内部一律**帧数**（AGENTS 底线：内部一切用帧号）。秒只出现在两个地方：
配置里的默认值、界面上显示给用户看的那几位小数。
"""

from dataclasses import dataclass
from fractions import Fraction

from ..timeline.timecode import frame_to_sec, sec_to_frame

#: 不带动画。空串也当它 —— 手写配置里容易留个空字符串。
NONE = "none"

#: 兜底时长（秒）。用户习惯 0.3~0.5s，默认取中间的 0.5。
DEFAULT_SEC = Fraction(1, 2)
#: 策略里的兜底秒数范围。新口径下动画最短就是 0 秒（=不播），所以下限取 0。
MIN_SEC = Fraction(0)
MAX_SEC = Fraction(7, 10)
#: 旧口径"给字幕留几帧完整显示"留下的字段。新口径不再用它，固定 0；
#: 保留只是为了已写死的配置和界面接口不突然少字段（见 animation_preset_io）。
MIN_HOLD_FRAMES = 0
#: 唯一的防爆上限：手写配置再大也不能把 ASS 撑爆（600 帧 @30fps = 20 秒）。
MAX_FRAMES = 600

#: 时间轴 JSON 里认的字段
FIELDS = ("preset", "frames")


@dataclass(frozen=True)
class AnimationPolicy:
    """时长策略。写在预设表的 `policy` 里，代码里的是兜底值。

    `min_sec` / `max_sec` / `min_hold_frames` 是**旧口径**的夹时长参数，
    `fit_to_line` 已经不再用它们（上限只看这一行的帧数），保留是为了旧配置和
    界面接口不突然少字段；只有 `default_sec` 还在用（没写 frames 时的默认时长）。
    """

    min_sec: Fraction = MIN_SEC
    max_sec: Fraction = MAX_SEC
    default_sec: Fraction = DEFAULT_SEC
    min_hold_frames: int = MIN_HOLD_FRAMES

    def as_dict(self) -> dict:
        """给前端/接口看的写法（秒是小数，帧是整数）。"""
        return {
            "min_sec": round(float(self.min_sec), 3),
            "max_sec": round(float(self.max_sec), 3),
            "default_sec": round(float(self.default_sec), 3),
            "min_hold_frames": self.min_hold_frames,
        }


@dataclass(frozen=True)
class AnimationSpec:
    """一条字幕（或整片）的入场动画。

    `preset = "none"` 表示不加动画；`frames = None` 表示用预设自带的默认时长；
    `frames = 0` 表示"选了预设但时长为 0"——渲染时同没动画，但时间轴必须原样
    保留 preset+0，否则面板会把用户选的预设显示成没选。
    """

    preset: str = NONE
    frames: int | None = None
    #: 非空 = 这一行的文字层由整行特效烘焙负责（金粉/冰雪）；
    #: 这个字段只由渲染链路解析出来，时间轴 JSON 里不存，`to_dict` 也不写回。
    effect: str = ""

    @classmethod
    def from_dict(cls, data) -> "AnimationSpec":
        """从时间轴 JSON 读。写坏了要说清是哪个字段，不静默吞掉。"""
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError(f"动画配置要是一个对象，收到 {type(data).__name__}")

        unknown = set(data) - set(FIELDS)
        if unknown:
            raise ValueError(
                f"动画配置里有不认识的字段：{'、'.join(sorted(unknown))}。"
                f"支持的是：preset、frames")

        preset = str(data.get("preset") or NONE).strip() or NONE
        frames = data.get("frames")
        if frames is None:
            return cls(preset=preset, frames=None)
        return cls(preset=preset, frames=_checked_frames(frames))

    def to_dict(self) -> dict:
        data: dict = {"preset": self.preset}
        if self.frames is not None:
            data["frames"] = self.frames
        return data

    @property
    def is_none(self) -> bool:
        """这次到底播不播动画。frames=0 也当不播 —— 选了预设但时长是 0。"""
        return self.preset in ("", NONE) or self.frames == 0


def _checked_frames(value) -> int:
    """帧数校验：收 0~MAX_FRAMES 的整数。0 合法 = 有预设、时长 0（渲染不播）。

    前端传 15.0 这种整数值浮点也认（JSON 常见）。
    """
    if isinstance(value, bool):
        raise ValueError(f"动画帧数要是整数，收到 {value!r}")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        raise ValueError(f"动画帧数要是整数，收到 {value!r}")
    if not 0 <= value <= MAX_FRAMES:
        raise ValueError(f"动画帧数要在 0~{MAX_FRAMES} 之间，收到 {value}")
    return value


def resolve_frames(animation: AnimationSpec, fps: Fraction,
                   policy: AnimationPolicy,
                   preset_default_sec=None) -> int:
    """这次动画到底几帧：显式帧数优先（0 就 0），否则按预设默认秒数换算。"""
    if animation.frames is not None:
        return animation.frames
    base = policy.default_sec if preset_default_sec is None else Fraction(preset_default_sec)
    return sec_to_frame(base, fps)


def fit_to_line(animation: AnimationSpec, fps: Fraction, line_frames: int,
                policy: AnimationPolicy,
                preset_default_sec=None,
                preset_max_sec=None) -> tuple["AnimationSpec", str]:
    """把动画时长夹进"这一行放得下"的范围。

    口径跟剪映一致：**最长 = 这一行的帧数，最短 = 0 帧**（0 = 不播动画）。
    不再减 `min_hold_frames`，也不再受预设/全局秒数上限限制——字幕 3 秒时动画
    最长就该是 3 秒。只有 `MAX_FRAMES` 这个防 ASS 标签爆炸的上限还留着。

    `policy` 里只用到 `default_sec`（经 `resolve_frames`）；`preset_max_sec`
    是为旧调用方保留的参数，新口径不再用它夹时长。

    返回 `(新 spec, 提醒)`；只有"放得太长被夹短"才提醒，0 帧和没动过都不提醒。
    """
    if animation.is_none:
        return animation, ""
    frames = resolve_frames(animation, fps, policy, preset_default_sec)
    limit = max(0, min(line_frames, MAX_FRAMES))
    if limit <= 0:
        # 这一行连 1 帧都没有：只能 0 帧（不播动画），这不算"被夹短"，不提醒
        return AnimationSpec(preset=animation.preset, frames=0), ""
    clamped = min(frames, limit)
    if clamped == frames:
        # 没动过也把帧数落定：下游（渲染）不用再拿 fps 换一遍
        return AnimationSpec(preset=animation.preset, frames=clamped), ""
    why = (f"这一行只有 {line_frames} 帧" if line_frames < MAX_FRAMES
           else f"最多 {MAX_FRAMES} 帧")
    return (AnimationSpec(preset=animation.preset, frames=clamped),
            f"「{animation.preset}」动画放 {frames} 帧太长（{why}），已缩到 {clamped} 帧")


def seconds_of(frames: int, fps: Fraction) -> float:
    """帧数 → 秒，给界面显示用（保留两位小数）。"""
    return round(float(frame_to_sec(frames, fps)), 2)
