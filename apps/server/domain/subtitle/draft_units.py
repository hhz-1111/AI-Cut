"""剪映草稿的**位置和面板值**换算。

管两件事：
  1. 归一化位置（transform_x/y）→ 导出画面的像素中心
  2. 草稿值 ↔ 剪映面板上显示的数字

**字号 / 描边 / 字间距的标定不在这里** —— 那些是"视觉尺寸"，
要拿成片量才能标定，放在 draft_sizing.py。

已验证的公式（实测三帧零误差）：
    位置   y_px = (1 - transform_y) / 2 × 导出高
           x_px = (1 + transform_x) / 2 × 导出宽

来自 pyJianYingDraft 源码（剪映自己的映射，不是猜的）：
    描边 UI 值 → 归一化   width = ui_width / 100 × 0.2
    字号 UI 值 → text_size  text_size = round(font_size × 6)
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Canvas:
    """导出画布尺寸。

    注意：**字号换算不用它**（字号是绝对尺寸）。它只用于位置。
    """

    width: int
    height: int


def position_of(transform_x: float, transform_y: float,
                canvas: Canvas) -> tuple[int, int]:
    """归一化位置 → 像素坐标（文字中心）。

    剪映的坐标是 [-1, 1]：0 是正中，+1 是上/右，-1 是下/左。
    实测验证：transform_y -0.4391 + 导出高 1920 → 第 1381.5 行，
    跟成片里量出来的字幕中心完全一致（三帧零误差）。
    位置**确实**按画布等比（跟字号不一样），因为它是相对坐标。
    """
    x = (1.0 + transform_x) / 2.0 * canvas.width
    y = (1.0 - transform_y) / 2.0 * canvas.height
    return round(x), round(y)


def panel_y_of(transform_y: float, canvas: "Canvas") -> int:
    """草稿的 transform_y → 剪映面板上显示的那个 Y 数字。

    **两个数是同一个量，只差一个"导出高"** —— 实测零误差：

        草稿 transform_y = -0.4390625
        面板显示 Y       = -843
        -0.4390625 × 1920 = -843.0000

    推导过程（三个数要互相自洽）：
        画布中心        960
        字幕中心实测    1381.5   → 实际往下偏 421.5 像素
        transform_y × (导出高/2) = -421.5   ← 负号表示往下
        面板 Y           -843    = transform_y × 导出高

    所以 `segment.py` 那句"单位是半个画布高"说的是 **transform_y**；
    面板显示的是它的像素值（基准是**整**画布高），两者差 2 倍。

    范围：实测用户把字幕挪到面板 Y = -1000（transform_y = -0.5208）也正常，
    所以 **transform_y 可以到 ±1**（面板 ±画布高），文字块允许移出画面。
    （我一度按"半个画布高"推成 ±0.5，那是错的 —— 用实测样本纠正了。）
    """
    return round(transform_y * canvas.height)


def transform_y_of(panel_y: float, canvas: "Canvas") -> float:
    """剪映面板的 Y → 草稿的 transform_y。面板值除以导出高就是它。"""
    if canvas.height <= 0:
        raise ValueError("画布高度不能是 0")
    return panel_y / canvas.height


def pixel_offset_y_of(transform_y: float, canvas: "Canvas") -> float:
    """transform_y → 相对画面中心的像素偏移（**向下为正**）。

    这个量最直观：字幕往下移了多少像素。
    实测 -0.4390625 在 1920 高的画面上 → 往下 421.5 像素。
    """
    return -transform_y * canvas.height / 2.0


def panel_x_of(transform_x: float, canvas: "Canvas") -> int:
    """草稿的 transform_x → 面板上的 X 数字。

    跟 Y 同理，但基准是**画布宽**（transform_x 的单位是半个画布宽）。

    实测验证（白底样本「10月14日 (3)改」）：草稿 -0.08518518、
    导出宽 1080 → 面板 X = -92，成片里字幕墨迹中心实测 494.5，
    公式算 494.0，差 0.5 像素。
    """
    return round(transform_x * canvas.width)


def ui_border_width(normalized_width: float) -> float:
    """归一化描边宽度 → 剪映界面上显示的值（0~100）。

    反推 pyJianYingDraft 的映射：width = ui / 100 × 0.2
    所以 ui = width / 0.2 × 100。实测草稿 0.08 ↔ 界面 40、0.14 ↔ 界面 70。

    圆整到 2 位：浮点除法会出 70.00000029802322 这种噪声，
    存进配置里很难看，而且用户要在前端手改这个值。
    """
    return round(normalized_width / 0.2 * 100.0, 2)


def ui_font_size(font_size: float) -> int:
    """font_size → 剪映素材里的 text_size 字段（= font_size × 6）。"""
    return int(round(font_size * 6))
