"""整行特效的「文字层」：用和出片同一个 libass 把一行字幕画成透明 RGBA。

为什么不用 drawtext 自己画：特效行只是换一种画法，字体、描边、阴影必须和
其它字幕一模一样；**能保证一致的只有 libass 本身**。所以这里拼一份只含这一行的
单行 ASS，交给 ffmpeg 的 ass 滤镜画。

为什么不用 `ass:alpha=1`：实测（ffmpeg 9.0.2）它输出的半透明像素 RGB 不对，
没法直接当直通 alpha 用。改成**同一个字在黑底、白底各画一帧**，再按
`out = fg*a + bg*(1-a)` 解出 alpha 和颜色 —— 对任何 libass 样式都成立：
黑描边在半透明像素上也能把 alpha 正确还原出来（直接拿黑底亮度当 alpha 会把描边丢掉）。

坐标口径：画布和出片一致，位置用样式自己的 `\\pos`，所以裁切前是一整张画布图。
"""

import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from ...domain.subtitle.ass_event import dialogue
from ...domain.subtitle.ass_text import rich_markup
from ...domain.subtitle.ass_writer import SCRIPT_INFO, STYLE_FORMAT, build_style_line
from ...domain.subtitle.style import SubtitleStyle
from ..media import find_ffmpeg
from .fonts import FONTS_SUBDIR, prepare_fonts

#: 渲染用的帧率。ASS 时间精度是厘秒，100fps 时一帧正好 1 厘秒，时间不会取整走样。
RENDER_FPS = Fraction(100, 1)

#: 黑底/白底两帧的像素值
WHITE = 255


class _BudgetedCache:
    """有上限的数组缓存：超预算按最久没用的淘汰（1080p 一张图就 33MB，不能无限存）。"""

    def __init__(self, budget: int) -> None:
        self.budget = budget
        self._items: dict[tuple, object] = {}
        self._bytes: dict[tuple, int] = {}
        self._order: list[tuple] = []
        self._total = 0

    def get(self, key):
        return self._items.get(key)

    def put(self, key, value, size: int) -> None:
        if key in self._items:
            return
        self._items[key] = value
        self._bytes[key] = size
        self._order.append(key)
        self._total += size
        while self._total > self.budget and self._order:
            oldest = self._order.pop(0)
            self._total -= self._bytes.pop(oldest, 0)
            self._items.pop(oldest, None)


class EffectTextRenderer:
    """把一行字幕栅格成透明 RGBA；同一参数只画一次（缓存有上限）。"""

    #: 文字层缓存预算：整行 150MB、逐字 300MB（1080p 一行约 33MB）
    LINE_BUDGET = 150 * 1024 * 1024
    CHAR_BUDGET = 300 * 1024 * 1024

    def __init__(self, fonts_root, ffmpeg: str | None = None) -> None:
        self.fonts_root = Path(fonts_root) if fonts_root else None
        self.ffmpeg = ffmpeg or _find_ffmpeg()
        self._lines = _BudgetedCache(self.LINE_BUDGET)
        self._chars = _BudgetedCache(self.CHAR_BUDGET)

    def available(self) -> bool:
        return bool(self.ffmpeg)

    def whole_line(self, text: str, style: SubtitleStyle,
                   canvas: tuple[int, int],
                   highlight=()) -> np.ndarray | None:
        """整行 RGBA（画布尺寸，直通 alpha，0~1 浮点）。"""
        key = ("line", text, _style_key(style), canvas, highlights_key(highlight))
        cached = self._lines.get(key)
        if cached is None:
            images = self._render(text, style, canvas, per_char=False,
                                  highlight=highlight)
            if images is None:
                return None
            cached = images[0]
            self._lines.put(key, cached, cached.nbytes)
        return cached

    def per_char(self, text: str, style: SubtitleStyle,
                 canvas: tuple[int, int],
                 highlight=()) -> list[np.ndarray] | None:
        """逐字 RGBA（每个都是画布尺寸，只有那个字有墨迹）。"""
        key = ("chars", text, _style_key(style), canvas, highlights_key(highlight))
        cached = self._chars.get(key)
        if cached is None:
            images = self._render(text, style, canvas, per_char=True,
                                  highlight=highlight)
            if images is None:
                return None
            cached = images
            self._chars.put(key, cached, sum(image.nbytes for image in images))
        return cached

    def _render(self, text, style, canvas, per_char: bool, highlight=()):
        work = Path(tempfile.mkdtemp(prefix="cut_fx_text_"))
        try:
            # 必须用彩色底：整行特效的文字层要保留原字幕的填充色/描边色
            # （红描边字幕不能被特效洗成白描边）。粒子/辉光只看 alpha，不受影响。
            events = (_char_events(text, style, canvas, highlight) if per_char
                      else [(0, 2, _line_text(text, style, canvas, highlight))])
            _save_ass(work, style, canvas, events)
            fonts = prepare_fonts(work, self.fonts_root)
            frames = _run_ffmpeg(self.ffmpeg, work, canvas, len(events) * 2, fonts)
            if frames is None:
                return None
            return [_decompose(frames[2 * index], frames[2 * index + 1])
                    for index in range(len(events))]
        finally:
            shutil.rmtree(work, ignore_errors=True)


def highlights_key(highlight) -> str:
    """逐字覆盖的缓存指纹：同一行文字/样式，换了选字颜色也得重新画。"""
    parts = []
    for item in highlight or ():
        if not isinstance(item, dict):
            continue
        parts.append("|".join(f"{key}={item.get(key)}" for key in
                              ("start", "end", "color", "outline_color",
                               "size_pct", "hidden")))
    return "~".join(parts) or "none"


def _style_key(style: SubtitleStyle) -> tuple:
    return (style.font, style.size, style.primary_color, style.outline_color,
            style.outline_width, style.shadow_depth, style.bold, style.x, style.y,
            style.width_scale, style.letter_spacing, style.extra_tags)


def _base_tags(style: SubtitleStyle, canvas: tuple[int, int]) -> str:
    tags = [style.position_tag(canvas)]
    if style.extra_tags.strip():
        tags.append(style.extra_tags.strip())
    return "".join(tags)


def _line_text(text: str, style: SubtitleStyle, canvas: tuple[int, int],
               highlight=()) -> str:
    """整行文本：逐字覆盖（颜色/描边/字号/选字透明）走 `rich_markup`，
    这样特效行的文字层和普通 ASS 行是同一套逐字样式（审计 P1-4）。
    """
    body = rich_markup(text, None, style, 0, canvas,
                       style.scaled_values(canvas)[0], highlights=highlight)
    return f"{{{_base_tags(style, canvas)}}}{body}"


def _char_events(text: str, style: SubtitleStyle, canvas: tuple[int, int],
                 highlight=()):
    """每个字一条事件，其余字用 `\\alpha&HFF&` 藏起来 —— 这样字的位置不动。

    藏其他字用同样一份逐字覆盖实现：在每个字的位置加一条 `hidden`，
    逐字颜色/字号照样生效，不用另造一套标签。
    """
    base = _base_tags(style, canvas)
    base_font = style.scaled_values(canvas)[0]
    events = []
    for index in range(len(text)):
        marks = _hide_others(highlight, index, len(text))
        body = rich_markup(text, None, style, 0, canvas, base_font,
                           highlights=marks)
        events.append((2 * index, 2 * index + 2, f"{{{base}}}{body}"))
    return events


def _hide_others(highlight, visible: int, count: int) -> tuple[dict, ...]:
    """保留原来的逐字覆盖，再把"除第 visible 个之外"的字都标成透明。"""
    marks = [dict(item) for item in highlight or () if isinstance(item, dict)]
    marks.extend({"start": index, "end": index + 1, "hidden": True}
                 for index in range(count) if index != visible)
    return tuple(marks)


def _save_ass(work: Path, style: SubtitleStyle, canvas: tuple[int, int], events) -> None:
    width, height = canvas
    blocks = [
        SCRIPT_INFO.format(width=width, height=height),
        "[V4+ Styles]\n" + STYLE_FORMAT + "\n" + build_style_line(style, canvas),
        "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text",
    ]
    for start, end, body in events:
        blocks.append(dialogue(1, start, end, RENDER_FPS, "", body))
    (work / "fx_text.ass").write_text("\n".join(blocks) + "\n",
                                      encoding="utf-8", newline="\n")


def _run_ffmpeg(ffmpeg: str | None, work: Path, canvas, count: int,
                fonts: str | None):
    if not ffmpeg:
        return None
    fonts_arg = f":fontsdir={fonts or FONTS_SUBDIR}" if fonts else ""
    width, height = canvas
    # 黑底/白底交替出帧，再用 `_decompose` 解 alpha。
    # 背景必须是 rgb24：ffmpeg 9 里 ass 画在 gray 上会丢掉文字颜色（红描边变白）。
    step = "if(eq(mod(N,2),0),0,255)"
    source = (f"color=c=black:s={width}x{height}:r={int(RENDER_FPS)}:d={count},"
              f"format=rgb24,geq=r='{step}':g='{step}':b='{step}'")
    command = [str(ffmpeg), "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", source,
               "-vf", f"ass=fx_text.ass{fonts_arg}",
               "-frames:v", str(count),
               "-f", "rawvideo", "-pix_fmt", "rgba", "-"]
    try:
        done = subprocess.run(command, cwd=work, capture_output=True)
    except OSError:
        return None
    size = width * height * 4
    if done.returncode != 0 or len(done.stdout) < size * count:
        return None
    return [np.frombuffer(done.stdout[index * size:(index + 1) * size], np.uint8)
            .reshape(height, width, 4) for index in range(count)]


def _decompose(black: np.ndarray, white: np.ndarray) -> np.ndarray:
    """黑底/白底两帧 → 直通 alpha RGBA（0~1）。"""
    black_rgb = black[:, :, :3].astype(np.float32)
    delta = white[:, :, :3].astype(np.float32) - black_rgb
    alpha = np.clip(1.0 - delta.mean(axis=2) / WHITE, 0.0, 1.0)
    safe = np.where(alpha > 1e-3, alpha, 1.0)[:, :, None]
    color = np.clip(black_rgb / safe / WHITE, 0.0, 1.0)
    return np.dstack([color, alpha]).astype(np.float32)


def write_png(path: Path, rgba: np.ndarray) -> bool:
    """写带 alpha 的 PNG（中文路径不能用 cv2.imwrite）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    bgra = (np.clip(rgba, 0, 1) * 255).astype(np.uint8)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(bgra, cv2.COLOR_RGBA2BGRA))
    if not ok:
        return False
    path.write_bytes(buffer.tobytes())
    return True


def _find_ffmpeg() -> str | None:
    try:
        return str(find_ffmpeg())
    except Exception:  # noqa: BLE001 —— 找不到就是不可用，别在装配阶段炸
        return None
