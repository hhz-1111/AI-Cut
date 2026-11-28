"""估算一行字幕的字墨宽度，以及底框矩形该画多大。

**为什么要在后端估**：libass 没有"这段字有多宽"的接口。底框是另一条矢量绘制
的 Dialogue，画之前就得知道宽度 —— 估窄了字会从框里探出来，估宽了框空一大圈。

**下面这些系数是拿真渲染量出来的**（720p 画布、Fontsize 94、思源黑体 Heavy，
用 `workspace/_tmp/box_probe` 的探针量墨迹宽）：
    中文 / 全角标点   advance ≈ 63.6px = 1.14 × 墨迹高（56px）
    ASCII 字母 / 数字          ≈ 41.6px = 0.74 × 墨迹高（小写、数字约 0.69）
    半角空格                   ≈ 14.0px = 0.25 × 墨迹高
    半角标点                   ≈ 22.4px = 0.40 × 墨迹高
    全角空格（U+3000）跟汉字一样宽。

**为什么不直接照 1.0em / 0.55em / 0.3em 用**：那套是浏览器预览的口径（预览把
CSS 的 1em 当墨迹高）。libass 真渲时汉字 advance 比墨迹高还宽一截，按 1.0 估会
窄 10% 以上，长句的字就会贴边/出框。所以按实测值往上取，再乘 5% 保险 ——
宁可宽 5%，也不能让字贴边（这是 task-11 明确的要求）。
"""

import unicodedata
from dataclasses import dataclass

#: 各类字符的 advance 相对"墨迹高"的倍数，见文件头的实测数据。
WIDE_RATIO = 1.15      # 汉字、全角标点
LETTER_RATIO = 0.72    # ASCII 字母/数字（实测大写 0.74、小写和数字 0.69，取中偏上）
SPACE_RATIO = 0.25     # 半角空格
PUNCT_RATIO = 0.40     # 半角标点

#: 保守余量：底框宁可宽 5%，也别让字探出框。
WIDTH_MARGIN = 1.05

#: 底框内边距占墨迹高的比例（对齐预览：左右各 0.3），以及底框总高（1.5 倍墨迹高）。
PAD_X_RATIO = 0.30
BOX_HEIGHT_RATIO = 1.50


@dataclass(frozen=True)
class BoxMetrics:
    """底框在当前画布上的尺寸（像素）。"""

    width: float
    height: float
    radius: float


def text_width_px(text: str, ink_height: float) -> float:
    """单行字墨宽度的估算值（像素）。

    现在的字幕都是单行（WrapStyle=2，文案里没有 `\\N`）。真出现换行时这里
    不做两行排版，只按最宽的一行算 —— 底框按最长行画，至少不会比字窄。
    """
    return max((_line_width(line, ink_height) for line in _lines(text)),
               default=0.0)


def box_metrics(text: str, ink_height: float, scale_x: float = 1.0,
                letter_spacing: float = 0.0, radius: float = 0.0) -> BoxMetrics:
    """一行文字的底框：宽 = 文字宽 × 横向加宽 + 字距 + 左右内边距。

    `scale_x` 是 ASS 的 ScaleX 倍数（1.08 表示加宽 8%）；`letter_spacing` 是
    ASS 的 Spacing（像素）；`radius` 是已经按画布换算好的圆角半径（像素）。
    """
    text = _lines(text)
    widest = max(((text_width_px(line, ink_height), len(line)) for line in text),
                 default=(0.0, 0))
    width, chars = widest
    body = width * scale_x + letter_spacing * max(chars - 1, 0)
    return BoxMetrics(width=body + 2 * PAD_X_RATIO * ink_height,
                      height=BOX_HEIGHT_RATIO * ink_height,
                      radius=radius)


def char_ratio(char: str) -> float:
    """一个字符的 advance 占墨迹高的倍数（按字符类别取实测值）。"""
    if char == " ":
        return SPACE_RATIO
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return WIDE_RATIO
    if char.isalnum():
        return LETTER_RATIO
    return PUNCT_RATIO


def _lines(text: str) -> list[str]:
    """按真换行和 ASS 的 `\\N` 切行（不引入多行排版，只可能取最长一行）。"""
    return text.replace("\\N", "\n").split("\n")


def _line_width(text: str, ink_height: float) -> float:
    return sum(char_ratio(char) for char in text) * ink_height * WIDTH_MARGIN
