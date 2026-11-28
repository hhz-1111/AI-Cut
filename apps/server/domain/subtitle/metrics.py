"""字高换算：把"我要多高的字"翻译成 ASS 的 Fontsize。

**为什么需要这一层**：剪映的"字号"和 ASS 的 `Fontsize` 不是一套度量，
同一个数字出来的字高不一样。而且 libass 的 Fontsize 是按字体自身度量缩放的，
汉字墨迹只占其中一部分 —— 直接填数字必然对不上。

**怎么标定的**：拿剪映原片（`workspace/成片_真片子试跑.mp4`，720×1280）
里那句「告别粗壮的大妈身材」当基准，反复渲染试字号，直到墨迹高、
墨迹宽跟原片对上。实测结论：

    画布 720×1280 + 思源黑体 Heavy + Fontsize 94 → 墨迹高 56px

这个点写成锚点（`_ANCHOR`），别的画布按高度等比换算；**别的字体**用
`fonts.FontChoice.ink_ratio` 做相对修正（换字体不再整片变大变小，见 fonts.py）。
比"拟合一个系数"可靠 —— 系数会随量法口径漂，锚点不会。

**基准画布是 1080×1920**。所有"字高/坐标"数值都按这个尺寸定义。
"""

from dataclasses import dataclass

from .fonts import ink_ratio_of

#: 基准画布。所有"字高/坐标"数值都按这个尺寸定义，别的画布等比缩放。
REFERENCE_WIDTH = 1080
REFERENCE_HEIGHT = 1920
#: 墨迹高/字号（SDF 栅格器和花字布局共用；改它两边一起变）。
#: ⚠️ 这是"浏览器 em"口径（ffmpeg drawtext 同口径），不是 libass Fontsize 口径。
INK_TO_FONT = 0.92


@dataclass(frozen=True)
class FontAnchor:
    """一个实测标定点：这个画布高度下，这个 Fontsize 得到这个墨迹高。"""

    canvas_height: int
    font_size: float
    ink_height: float


#: 实测标定点：720p 画布上，Fontsize 94 得到墨迹高 56px。
#:
#: ⚠️ 「墨迹高」这个量**跟量法耦合**，锚点必须跟量法配套：
#:    · 严阈值（只算纯色填充）→ 56px   ← 用这个
#:    · 宽阈值（含抗锯齿）    → 59px
#:    同一句话两种量法差 3px。`scripts/measure_style.py` 用的是严阈值
#:    （取众数色那套），所以这里也必须用 56，不能混。
#:    文本内容也会影响高度（含骨、月这种下伸部的字更高），
#:    但**字号↔墨迹高的线性关系不变** —— 两边同渲染同量法，比值稳定。
_ANCHOR = FontAnchor(canvas_height=720, font_size=94, ink_height=56)

#: libass 真渲染出来的墨迹高 / `size_pct` 的名义墨迹高。
#:
#: 为什么不是 1：锚点 56px 是**严阈值**（只算纯色填充）在 720p 小字号上量的，
#: 会把抗锯齿边缘裁掉一点；拿锚点原句「告别粗壮的大妈身材」在 200px、同一阈值下
#: 重量，特黑体墨迹高/字号 = 0.645，而锚点是 0.5957 → 真渲染比名义值高约 8%。
#: 花字 PNG（按墨迹高精确栅格）和前端 DOM 预览要用这个系数去对齐 **ASS 实际画出来的
#: 大小**，否则花字/预览会比普通字幕小 8%（用户报的"选花字字号变小"）。
RENDERED_INK_RATIO = 1.08268

#: 剪映对字做了横向加宽。原片实测每字进距 68.2px，
#: 思源黑体 Heavy 标准渲染是 62.9px，比值 1.084。
#: 这个值只留给剪映草稿转换用（剪映工程里的 ScaleX 语义就是 108）。
JIANYING_WIDTH_SCALE = 108

#: Cut 自己烧字幕用的默认横向加宽。2026-10-23 复核 sample_v09 原片：
#:   原片：墨迹高 62px、每字进距 68.0px、整行宽/墨迹高 = 7.5645；
#:   我们（宽 1.08）：墨迹高 60px、每字进距 68.5px、整行宽/墨迹高 = 7.9667。
#: 按 1.08 烧出来比原片**横向更宽**（尤其墨迹高略小时更明显）。
#: 在墨迹高对齐后，宽度系数 1.03 整行宽/墨迹高 = 7.60，与原片 7.56 最接近
#: （1.08 是当初按剪映模板定的；这条原片不是剪映默认字体，所以按实测改）。
DEFAULT_WIDTH_SCALE = 1.0

#: 描边粗细占字高的比例。原片实测：墨迹高 56px 时描边约 5.5px。
class FontMetricsError(ValueError):
    """字高或画布尺寸不合法。消息要说人话。"""


def ass_font_size(ink_height_px: float, font: str | None = None) -> float:
    """汉字墨迹高度（像素）→ ASS Fontsize。

    `font` 是这个字体在 `fonts.py` 登记表里的名字（label / 内部名都行）：
    libass 的 Fontsize 按字体度量缩放，同一个 Fontsize 不同字体的墨迹高不一样，
    所以要按字体取系数；没登记的字体回退特黑体锚点（和旧行为一致）。

    换算跟画布无关，画布缩放由调用方在算 ink_height 之前做掉。
    """
    if ink_height_px <= 0:
        raise FontMetricsError(f"字高要大于 0，收到 {ink_height_px}")
    return ink_height_px / ink_ratio_of(font)


def rendered_ink_height(ink_height_px: float) -> float:
    """名义墨迹高 → libass 实际画出来的墨迹高（见 `RENDERED_INK_RATIO`）。"""
    return ink_height_px * RENDERED_INK_RATIO


def scale_factor(from_height: int, to_height: int) -> float:
    """两个画布高度之间的缩放比。"""
    if from_height <= 0:
        raise FontMetricsError("原始画布高度不能是 0")
    if to_height <= 0:
        raise FontMetricsError("目标画布高度不能是 0")
    return to_height / from_height
