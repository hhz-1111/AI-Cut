"""验收：10 个字幕入场动画真的动了吗（真渲染 + 量像素）。

单测只能证明"标签拼对了"；动画到底动没动、动的是不是那个方向，只能烧成视频再量。
跑法：
    .venv\\Scripts\\python.exe scripts\\verify_text_animation.py
产物：workspace/reports/text_animation_verify/（每条的 mp4 + 抽帧 + 对照图）
"""

import subprocess
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.subtitle import (  # noqa: E402
    AnimationSpec, SubtitleLine, SubtitleStyle, build, load_catalog,
)

FPS = Fraction(30, 1)
CANVAS = (1080, 1920)
INK = 84.0
CENTER = (540.0, 960.0)
TEXT = "字幕动画测试"
PRE_ROLL = 12
HOLD = 12
OUT = ROOT / "workspace" / "reports" / "text_animation_verify"
CONFIG = ROOT / "config" / "text_animations.json"

ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Cut,Source Han Sans CN Heavy,{size},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,103,100,0,0,1,8,0,5,0,0,0,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


@dataclass(frozen=True)
class Numbers:
    """一帧的字幕区量测结果。"""

    bright: int
    max_value: int
    width: int
    height: int
    center_x: float
    center_y: float


def read_frame(video: Path, index: int) -> np.ndarray:
    """取第 index 帧（rgb24）。用 select 按帧号取，-ss 在 mp4 上会落到关键帧附近。"""
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video),
               "-vf", f"select=eq(n\\,{index})", "-frames:v", "1",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = subprocess.run(command, capture_output=True, check=True).stdout
    width, height = CANVAS
    return np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)


def numbers_of(frame: np.ndarray) -> Numbers:
    """字幕区（整帧）里"亮像素"的分布：数量、包围盒、中心。

    ⚠️ 阈值取 100 而不是 150：淡入到 40% 时字是"半亮"的（约 102），
    取 150 会把这一帧当成"没字幕"，缩小/放大这类半程还在淡入的动画就测不出来。
    """
    brightness = frame.astype(int)
    bright = brightness.max(axis=2) > 100
    if not bright.any():
        return Numbers(0, int(brightness.max()), 0, 0, 0.0, 0.0)
    rows, cols = np.where(bright)
    return Numbers(
        bright=int(bright.sum()),
        max_value=int(brightness.max()),
        width=int(cols.max() - cols.min()),
        height=int(rows.max() - rows.min()),
        center_x=float(cols.mean()),
        center_y=float(rows.mean()),
    )


def frames_of(preset) -> int:
    return max(1, round(float(preset.default_sec) * float(FPS)))


def render(preset, frames: int, tag: str = "") -> tuple[Path, dict[str, Numbers]]:
    """按预设渲染一小段，返回 (视频, 各关键帧的量测结果)。"""
    style = SubtitleStyle(font="宋体", size=INK, primary_color="#FFFFFF",
                          outline_width=8, shadow_depth=0, bold=True,
                          x=CENTER[0], y=CENTER[1], width_scale=1.0)
    line = SubtitleLine(start_frame=PRE_ROLL, end_frame=PRE_ROLL + frames + HOLD,
                        text=TEXT, animation=AnimationSpec(preset=preset.id, frames=frames))
    document = build([line], style, CANVAS, FPS, catalog=load_catalog(CONFIG))
    name = f"{preset.id}{tag}"
    ass_path = OUT / f"{name}.ass"
    ass_path.write_text(document.content, encoding="utf-8", newline="\n")

    total = PRE_ROLL + frames + HOLD + 6
    video = OUT / f"{name}.mp4"
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi",
               "-i", f"color=c=0x101010:s={CANVAS[0]}x{CANVAS[1]}:d={total / 30:.2f}:r=30",
               "-vf", f"ass={name}.ass:fontsdir=../../assets/fonts",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               video.name]
    subprocess.run(command, cwd=OUT, check=True)

    shots = {"start": PRE_ROLL, "early": PRE_ROLL + max(1, round(frames * 0.25)),
             "mid": PRE_ROLL + frames // 2,
             "end": PRE_ROLL + frames + 3, "settle": PRE_ROLL + frames + 8}
    measured = {name: numbers_of(read_frame(video, index)) for name, index in shots.items()}
    return video, measured


def check_fade(m) -> str:
    start, mid, end = m["start"], m["mid"], m["end"]
    if not (end.max_value > start.max_value + 60 and mid.max_value > start.max_value):
        return f"没有渐变：{start.max_value} → {mid.max_value} → {end.max_value}"
    return ""


def check_pop(m) -> str:
    """弹入会先冲到 1.1 倍再落回 1 倍，所以中间那一帧的像素比落定后还多。"""
    mid, end = m["mid"], m["end"]
    if mid.bright <= end.bright * 1.02:
        return f"没有回弹：中间 {mid.bright} 像素，落定 {end.bright}"
    return ""


def check_shrink(m) -> str:
    mid, end = m["mid"], m["end"]
    if mid.height <= end.height + 10:
        return f"没有缩小：中间高 {mid.height}，落定高 {end.height}"
    return ""


def check_grow(m) -> str:
    mid, end = m["mid"], m["end"]
    if mid.height >= end.height - 10:
        return f"没有长大：中间高 {mid.height}，落定高 {end.height}"
    return ""


def check_move_up(m) -> str:
    """向上滑动：起手是透明的，用"淡入完成前一点"那一帧比 y（那一帧已经看得见）。"""
    early, end = m["early"], m["end"]
    if early.center_y >= end.center_y + 6:
        return ""
    return f"没有往上走：早期 y {early.center_y:.0f} → 落定 y {end.center_y:.0f}"


def check_clip(m) -> str:
    start, mid, end = m["start"], m["mid"], m["end"]
    if start.bright * 2 > end.bright or mid.bright >= end.bright:
        return f"擦除没有逐步露出来：像素 {start.bright} → {mid.bright} → {end.bright}"
    return ""


def check_per_char(m) -> str:
    """逐字动画：中间那一帧只有前面几个字上屏，像素明显少于落定后。"""
    mid, end = m["mid"], m["end"]
    if mid.bright >= end.bright * 0.98:
        return f"没有逐个出现：中间 {mid.bright}，落定 {end.bright}"
    return ""


#: 每个预设对应哪种"动法"，以及怎么判定。
CHECKS = {
    "fade_in": check_fade,
    "slide_up": check_move_up,
    "pop_in": check_pop,
    "shrink_in": check_shrink,
    "shrink_in_2": check_shrink,
    "enlarge_in": check_grow,
    "typewriter_1": check_clip,
    "wipe_up": check_clip,
    "wave_in": check_per_char,
    "leap_in": check_per_char,
    "spring_in": check_pop,
    # 金粉/冰雪的文字部分现在是"从左往右揭开"；粒子贴图在导出层叠加，这里只验文字
    "gold_in": check_clip,
    "snow_in": check_clip,
}

#: 落定帧 vs 再等 5 帧，亮像素变化不能超过 3%（说明动画已经播完）。
SETTLE_TOLERANCE = 0.03

#: 验"时长确实可调"用的固定观察帧（动画开始后的第 9 帧）。
DURATION_PROBE = PRE_ROLL + 9


def check_duration(catalog) -> str:
    """同一句淡入：0.2 秒播到第 9 帧已经完成，0.7 秒才播到一半。"""
    preset = catalog.get("fade_in")
    short_video, _ = render(preset, 6, tag="_short")
    long_video, _ = render(preset, 21, tag="_long")
    short = numbers_of(read_frame(short_video, DURATION_PROBE)).max_value
    long = numbers_of(read_frame(long_video, DURATION_PROBE)).max_value
    print(f"\n时长可调：第 {DURATION_PROBE - PRE_ROLL} 帧亮度  0.2s → {short}  0.7s → {long}")
    if short - long < 40:
        return f"时长没起作用：0.2s 那一帧亮度 {short}，0.7s 是 {long}"
    return ""


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(CONFIG)
    if catalog.is_empty:
        print(f"读不到动画预设表：{CONFIG}")
        return 1

    problems: list[str] = []
    lines: list[str] = []
    for preset in catalog.presets:
        frames = frames_of(preset)
        _video, shots = render(preset, frames)
        start, mid, end = shots["start"], shots["mid"], shots["end"]
        reason = CHECKS.get(preset.id, check_fade)(shots)
        settle = abs(shots["end"].bright - shots["settle"].bright)
        if settle > SETTLE_TOLERANCE * max(shots["end"].bright, 1):
            reason = reason or (
                f"落定后还在动（像素 {shots['end'].bright} → {shots['settle'].bright}）")
        status = "OK  " if not reason else "FAIL"
        lines.append(
            f"{status} {preset.name:<6} {frames:>2}帧  "
            f"亮像素 {start.bright:>6}→{mid.bright:>6}→{end.bright:>6}  "
            f"高 {start.height:>4}→{mid.height:>4}→{end.height:>4}  "
            f"中心 ({start.center_x:>6.0f},{start.center_y:>6.0f})→"
            f"({end.center_x:>6.0f},{end.center_y:>6.0f})"
            + (f"  ← {reason}" if reason else ""))
        if reason:
            problems.append(f"{preset.name}：{reason}")
        print(lines[-1])

    log = OUT / "verify.log"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    duration_problem = check_duration(catalog)
    if duration_problem:
        problems.append(duration_problem)
    if problems:
        print("\n不通过：")
        for item in problems:
            print(f"  · {item}")
        return 1
    print(f"\n全部通过（{len(catalog.presets)} 个）。详情：{log}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
