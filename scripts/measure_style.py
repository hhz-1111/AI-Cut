"""从一条片子里量出字幕样式，输出可以直接用的样式 JSON。

量这四项（用户要求的全部）：**字号、位置、颜色、描边粗细**。
字体动画不量（用户拍板：不模仿）。

怎么量：
  1. 用项目自己的渲染器把这句话渲成「字形掩码」
  2. 在素材里搜索掩码的最佳落点（位置）
  3. 在最佳落点上「网格搜字号 + 横向缩放」，拿形状重合度（IoU）挑最像的
  4. 用掩码读素材像素的众数色（颜色）
  5. 描边粗细由标定曲线给出（渲染已知 Outline 量外扩，再去查素材）

用法：
    .venv\\Scripts\\python.exe scripts\\measure_style.py "片子.mp4" 705 "字幕文字"

第三个参数是**源片里的帧号**（挑选一帧字幕清晰、背景不花的）。
量完写出 config/style.json，出片就直接用这套样式。

⚠️ 依赖一个前提：**字体必须是特黑体**（实测项目用这个）。
换字体要重新标定 `domain/subtitle/metrics.py` 里的锚点。
"""

import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.subtitle import (  # noqa: E402
    NATIVE_CANVAS_HEIGHT,
    StyleTemplate,
    ass_font_size,
)
from server.domain.subtitle.metrics import REFERENCE_HEIGHT  # noqa: E402
from server.infra.media import find_ffmpeg, probe  # noqa: E402

WORK = ROOT / "workspace" / "style_measure"
OUT_FILE = ROOT / "config" / "style.json"

ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: T,Source Han Sans CN Heavy,{size},{fill},&H000000FF,&H00000000,&H00000000,-1,0,0,0,{scalex},100,0,0,1,{outline},0,5,0,0,0,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
Dialogue: 0,0:00:00.00,0:00:10.00,T,,0,0,0,,{tag} {text}
"""


@dataclass
class Measurement:
    font_size: float
    x: float
    y: float
    primary_color: str
    outline_width: float
    width_scale: float
    ink_height: int
    score: float


def _read_frame(video: Path, index: int, width: int, height: int) -> np.ndarray:
    raw = subprocess.run(
        [str(find_ffmpeg()), "-v", "error", "-i", str(video),
         "-vf", f"select=eq(n\\,{index})", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True)
    if len(raw.stdout) != width * height * 3:
        raise SystemExit(f"取不到第 {index} 帧（文件里可能没这么多帧）")
    return np.frombuffer(raw.stdout, dtype=np.uint8).reshape(height, width, 3)


def _render(font_size: float, scalex: float, text: str, cx: int, cy: int,
            canvas: tuple[int, int], outline: float = 0.0,
            fill: str = "&H00FFFFFF") -> np.ndarray:
    """渲一行字。默认画成白色、无描边，方便当字形掩码。"""
    width, height = canvas
    tag = "{\\pos(%d,%d)}" % (cx, cy)
    (WORK / "m.ass").write_text(
        ASS.format(w=width, h=height, size=font_size, scalex=scalex,
                   outline=outline, fill=fill, tag=tag, text=text),
        encoding="utf-8")
    png = WORK / "m.png"
    if png.exists():
        png.unlink()
    result = subprocess.run(
        [str(find_ffmpeg()), "-v", "error", "-y", "-f", "lavfi",
         "-i", f"color=black:s={width}x{height}:d=1",
         "-vf", "ass=m.ass:fontsdir=fonts", "-frames:v", "1", "m.png"],
        capture_output=True, cwd=WORK)
    if result.returncode != 0:
        raise SystemExit(result.stderr.decode("utf-8", "replace")[:400])
    raw = subprocess.run(
        [str(find_ffmpeg()), "-v", "error", "-i", "m.png",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, cwd=WORK)
    return np.frombuffer(raw.stdout, dtype=np.uint8).reshape(height, width, 3)


def _prepare_fonts() -> None:
    (WORK / "fonts").mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "assets" / "fonts").iterdir():
        if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
            target = WORK / "fonts" / path.name
            if target.exists():
                target.chmod(0o666)
            target.write_bytes(path.read_bytes())


def _mask(img: np.ndarray) -> np.ndarray:
    return img.sum(axis=2) > 200


def _band(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    if rows.size == 0:
        return None
    return int(rows[0]), int(rows[-1]), int(cols[0]), int(cols[-1])


def _search_anchor(mask: np.ndarray, frame: np.ndarray,
                   center: tuple[int, int]) -> tuple[int, int]:
    """在素材里找掩码的最佳落点（用亮度当"可能有字幕"的线索）。

    这里不假设字幕是什么颜色 —— 白色和金色都比背景亮，
    用「亮像素」当线索对两种颜色都成立。
    """
    bright = frame.sum(axis=2) > 520
    height = mask.shape[0]
    best = (-1, center[0], center[1])
    cx, cy = center
    for dy in range(-28, 29, 2):
        for dx in range(-20, 21, 2):
            shifted = np.roll(np.roll(mask, dy, axis=0), dx, axis=1)
            top = max(0, cy + dy - height // 2)
            window = bright[top:top + height]
            if window.shape != shifted.shape:
                continue
            score = int((shifted & window).sum())
            if score > best[0]:
                best = (score, cx + dx, cy + dy)
    return best[1], best[2]


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    """两个掩码各自裁到包围盒、缩放到同一尺寸后的交并比。"""
    box_a, box_b = _band(a), _band(b)
    if box_a is None or box_b is None:
        return 0.0
    ca = a[box_a[0]:box_a[1] + 1, box_a[2]:box_a[3] + 1]
    cb = b[box_b[0]:box_b[1] + 1, box_b[2]:box_b[3] + 1]
    h, w = 64, 320
    ys_a = (np.arange(h) * ca.shape[0] / h).astype(int)
    xs_a = (np.arange(w) * ca.shape[1] / w).astype(int)
    ys_b = (np.arange(h) * cb.shape[0] / h).astype(int)
    xs_b = (np.arange(w) * cb.shape[1] / w).astype(int)
    ma, mb = ca[ys_a][:, xs_a], cb[ys_b][:, xs_b]
    union = np.logical_or(ma, mb).sum()
    return float(np.logical_and(ma, mb).sum()) / float(union) if union else 0.0


def _subtitle_mask_in(frame: np.ndarray, hint: tuple[int, int, int, int]) -> np.ndarray:
    """素材里字幕的掩码：以 hint 为界的行带内，取「亮」的那些像素。"""
    top, bottom, _left, _right = hint
    bright = frame.sum(axis=2) > 520
    keep = np.zeros_like(bright)
    keep[max(0, top - 6):bottom + 7] = bright[max(0, top - 6):bottom + 7]
    return keep


def _search_style(target: np.ndarray, text: str, cx: int, cy: int,
                  canvas: tuple[int, int], seed_size: float):
    """网格搜字号和横向缩放，挑形状最像素材的那个组合。"""
    best = None
    for size in np.arange(seed_size * 0.80, seed_size * 1.21, 1.0):
        for scalex in (100, 103, 106, 108, 110, 113, 116):
            rendered = _mask(_render(size, scalex, text, cx, cy, canvas))
            score = _iou(target, rendered)
            if best is None or score > best[0]:
                best = (score, float(size), scalex, rendered)
    return best


def measure(video: Path, frame_index: int, text: str) -> Measurement:
    info = probe(str(video))
    canvas = (info.video.width, info.video.height)
    frame = _read_frame(video, frame_index, canvas[0], canvas[1])

    # 1. 先用一个粗掩码，在素材里找字幕大致落在哪
    seed_size = _font_size_for(NATIVE_CANVAS_HEIGHT, canvas[1])
    guess = (canvas[0] // 2, int(canvas[1] * 0.70))
    seed = _mask(_render(seed_size, 100, text, guess[0], guess[1], canvas))
    seed_box = _band(seed)
    cx, cy = _search_anchor(seed, frame, guess)
    half = (seed_box[1] - seed_box[0]) // 2
    target = _subtitle_mask_in(frame, (cy - half, cy + half, 0, canvas[0] - 1))

    # 2. 搜样式；3. 颜色取掩码内众数；4. 描边查标定表
    score, font_size, scalex, mask = _search_style(
        target, text, cx, cy, canvas, seed_size)
    box = _band(mask)
    pixels = frame[mask]
    color = Counter(tuple(int(v) for v in row) for row in pixels).most_common(1)
    rgb = color[0][0] if color else (255, 255, 255)
    outline = _outline_from_calibration(canvas, frame, text, cx, cy, font_size)

    return Measurement(
        font_size=round(font_size), x=float(cx), y=float(cy),
        primary_color="#%02X%02X%02X" % rgb,
        outline_width=outline, width_scale=scalex / 100,
        ink_height=box[1] - box[0] + 1, score=score,
    )


def _font_size_for(native_height: float, canvas_height: int) -> float:
    """按画布高度缩放锚点字号。"""
    return 94.0 * canvas_height / native_height


def _outline_from_calibration(canvas: tuple[int, int], frame: np.ndarray,
                              text: str, cx: int, cy: int, font_size: float) -> float:
    """描边粗细：量素材字幕的「外扩宽度」，再跟渲染标定表比。

    外扩宽度 = 含描边的整体宽度 − 填充宽度。这个量随 Outline 单调增，
    跟暗阈值无关，所以能反过来查。
    """
    fill = _mask(_render(font_size, 108, text, cx, cy, canvas))
    fill_box = _band(fill)
    if fill_box is None:
        return 5.5
    target = _subtitle_mask_in(frame, (fill_box[0] - 20, fill_box[1] + 20, 0,
                                       canvas[0] - 1))
    target_box = _band(target)
    if target_box is None:
        return 5.5
    target_grow = (target_box[1] - target_box[0] + 1) - (fill_box[1] - fill_box[0] + 1)

    best = (abs(target_grow), 5.5)
    for outline in np.arange(1.0, 12.1, 0.5):
        rendered = _mask(_render(font_size, 108, text, cx, cy, canvas,
                                 outline=outline))
        box = _band(rendered)
        if box is None:
            continue
        grow = (box[1] - box[0] + 1) - (fill_box[1] - fill_box[0] + 1)
        delta = abs(grow - target_grow)
        if delta < best[0]:
            best = (delta, float(outline))
    return round(best[1], 1)


def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__)
        return 2

    video, index, text = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    WORK.mkdir(parents=True, exist_ok=True)
    _prepare_fonts()

    print(f"量测：{video.name} 第 {index} 帧  「{text}」")
    got = measure(video, index, text)
    print(f"\n  字号      {got.font_size}   （墨迹高 {got.ink_height}px）")
    print(f"  位置      x={got.x:.0f}  y={got.y:.0f}")
    print(f"  颜色      {got.primary_color}")
    print(f"  描边      {got.outline_width}px")
    print(f"  横向加宽  {got.width_scale:.2f}")
    print(f"  形状重合  {got.score:.3f}（越高越可信，低于 0.5 建议换一帧重试）")

    template = StyleTemplate(
        font_size=got.font_size, x=got.x, y=got.y,
        primary_color=got.primary_color, outline_width=got.outline_width,
        width_scale=got.width_scale,
    )
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(
        json.dumps(template.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"\n样式已写入 {OUT_FILE}")
    print("出片时会自动用它（不用改代码）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
