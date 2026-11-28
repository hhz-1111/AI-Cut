"""量测用的"参考渲染"：把量到的字高当成尺子画一遍，拿到纯字形宽/笔画列数。

为什么要单独渲：总宽里既有"字被拉宽了"也有"字之间加了空隙"，两者能互相顶替，
只量总宽解不出来。参考渲染用**我们自己的 ASS 管线**（跟出片完全同一条路），
所以量出来的字高/字宽跟最终烧出来的是同一个口径。
"""

import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np

from ...domain.subtitle import (
    REFERENCE_HEIGHT,
    SubtitleLine,
    SubtitleStyle,
    build,
)
from ..media import find_ffmpeg
from ..render.fonts import prepare_fonts
from . import text_mask

#: 参考渲染帧率：一秒一帧，第 i 条字幕画在第 i 帧上。
REFERENCE_FPS = 1


class MeasureError(RuntimeError):
    """量测跑不起来（源片读不出来、参考渲染失败）。消息是给人看的。"""


def render_references(measured: list[dict], canvas, fonts_dir, options) -> list[dict]:
    """给每行样本各渲一帧，返回参考字高/字宽/填充密度/笔画段。"""
    styles = [_reference_style(item, canvas, options) for item in measured]
    workdir = Path(tempfile.mkdtemp(prefix="cut_style_"))
    try:
        fonts = prepare_fonts(workdir, fonts_dir)
        lines = [SubtitleLine(start_frame=index, end_frame=index + 1,
                              text=item["text"], style=style)
                 for index, (item, style) in enumerate(zip(measured, styles))]
        document = build(lines, styles[0], canvas, Fraction(REFERENCE_FPS, 1))
        document.save(workdir / "reference.ass")
        frames = _render_ass(workdir, fonts, len(measured), canvas, options)
        return [_reference_of(frame, options) for frame in frames]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _reference_style(item: dict, canvas, options) -> SubtitleStyle:
    """白字、不缩放 —— 只留字形本身，才好跟原片比。

    字号必须逐行用 `\\fs` 覆盖：ASS 的 Style 只有一份 Fontsize，
    build() 的逐行样式不会改字号；不覆盖的话所有参考帧都是同一个字号。
    描边按原片"有没有黑边"补上，不然填充色边界会比原片宽，字号量出来偏小。
    """
    width, height = canvas
    ink_height = max(int(item["ink_height"]), 1)
    factor = REFERENCE_HEIGHT / height
    outline = (options.reference_outline_pct / 100 * REFERENCE_HEIGHT
               if item.get("outline_color") else 0.0)
    return SubtitleStyle(
        font=options.font,
        size=ink_height * factor,
        primary_color="#FFFFFF",
        outline_color="#000000",
        outline_width=outline,
        width_scale=1.0,
        letter_spacing=0.0,
        bold=True,
        x=(width / 2.0) * factor,
        y=(height / 2.0) * factor,
    )


def _render_ass(workdir: Path, fonts: str | None, count: int, canvas, options):
    """一条 ffmpeg 命令直出 count 帧原始 RGB：一条片子只花这一次渲染。"""
    width, height = canvas
    fonts_arg = f":fontsdir={fonts}" if fonts else ""
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", f"color=black:s={width}x{height}:"
               f"r={REFERENCE_FPS}:d={count}",
               "-vf", f"ass=reference.ass{fonts_arg}", "-frames:v", str(count),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        raw = subprocess.run(command, capture_output=True, cwd=workdir,
                             timeout=options.frame_timeout_sec).stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MeasureError(f"参考渲染跑不起来：{exc}") from exc
    size = width * height * 3
    if len(raw) != size * count:
        raise MeasureError("参考渲染没出图，量不了字幕样式（字体装不上？）")
    return [np.frombuffer(raw[index * size:(index + 1) * size], dtype=np.uint8)
            .reshape(height, width, 3) for index in range(count)]


def render_candidate_frames(measured: list[dict], canvas, fonts_dir, options,
                            internals: list[str]) -> dict[str, list[np.ndarray]]:
    """字体识别用：每个候选字体、每行样本各画一帧，一次 ffmpeg 全渲完。

    为什么在这里而不是 font_match：渲染逻辑和"参考渲染"必须同一条路，
    字体识别拿到的字形才和量尺寸时用的口径一致。
    填充色用源片量到的颜色：同一个取色口径下，黄色字幕的填充密度才跟源片可比。
    """
    result = {name: [] for name in internals}
    if not measured or not internals:
        return result
    styles = [_candidate_style(item, canvas, options, name)
              for name in internals for item in measured]
    workdir = Path(tempfile.mkdtemp(prefix="cut_font_"))
    try:
        fonts = prepare_fonts(workdir, fonts_dir)
        lines = [SubtitleLine(start_frame=index, end_frame=index + 1,
                              text=item["text"], style=style)
                 for index, (style, item) in
                 enumerate(zip(styles, measured * len(internals)))]
        build(lines, styles[0], canvas, Fraction(REFERENCE_FPS, 1)) \
            .save(workdir / "reference.ass")
        frames = _render_ass(workdir, fonts, len(styles), canvas, options)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    for index, name in enumerate(internals):
        result[name] = frames[index * len(measured):(index + 1) * len(measured)]
    return result


def _candidate_style(item: dict, canvas, options, internal: str) -> SubtitleStyle:
    """候选字体的一帧样式：字号按这行的墨迹高，位置挪到字幕带里（find_text_mask 只扫那一段）。"""
    width, height = canvas
    ink_height = max(int(item["ink_height"]), 1)
    factor = REFERENCE_HEIGHT / height
    outline = (options.reference_outline_pct / 100 * REFERENCE_HEIGHT
               if item.get("outline_color") else 0.0)
    return SubtitleStyle(
        font=internal,
        size=ink_height * factor,
        primary_color=str(item.get("color") or "#FFFFFF"),
        outline_color=str(item.get("outline_color") or "#000000"),
        outline_width=outline,
        width_scale=1.0,
        letter_spacing=0.0,
        bold=False,
        x=(width / 2.0) * factor,
        y=(height * 0.75) * factor,
        # ASS 的 Style 只有一条 Fontname，逐帧换字体只能靠行内 \fn 覆盖
        extra_tags=f"\\fn{internal}",
    )



def _reference_of(frame: np.ndarray, options) -> dict:
    mask = text_mask.color_mask(frame, (255, 255, 255), options.color_tolerance)
    bbox = text_mask.bounding_box(mask)
    if bbox is None:
        return {"height": 0, "width": 0, "density": 0.0, "runs": ()}
    height, width = bbox[1] - bbox[0] + 1, bbox[3] - bbox[2] + 1
    region = mask[bbox[0]:bbox[1] + 1, bbox[2]:bbox[3] + 1]
    count = int(region.sum())
    return {"height": height, "width": width,
            "density": count / max(height * width, 1),
            "runs": text_mask.column_runs(region)}
