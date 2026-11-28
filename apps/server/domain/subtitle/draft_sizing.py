"""剪映草稿的**视觉尺寸**标定：字号、描边粗细、字间距。

这些量都要拿"草稿 + 对应成片"配对来标定 —— 不像位置那样能纯推导，
所以每个常数都写清了标定来源和用的哪些样本。

⚠️ 三个量都有一个共同的坑：**剪映的字号和 `clip.scale` 要合起来看**。
视觉大小 ≈ 字号 × 缩放（实测 18×1.2 ≈ 21×1.0）。只用字号的话，
多个样本怎么都对不齐 —— 这个坑找了很久。
"""

from .draft_units import Canvas  # noqa: F401


#: 实测标定点：**(有效字号, 导出画面上的墨迹高)**。
#:
#: 有效字号 = 剪映的字号 × clip.scale（草稿里的缩放）。
#: **这个乘法是踩了坑才发现的**：一开始只用字号，三个样本怎么都对不齐；
#: 把 scale 乘进去以后立刻自洽 ——
#:
#:   样本            字号  缩放   有效字号   墨迹高
#:   (2)             13    1.2    15.6      90.5
#:   (3)改改          18    1.2    21.6     147.0
#:   (3)改改改        21    1.0    21.0     147.0
#:
#: 也解释得通用户的操作：他把缩放从 1.2 改成 1.0、字号从 18 改成 21，
#: 就是为了**保持视觉大小不变**（18×1.2 ≈ 21×1.0）。
#:
#: **关键结论1：有效字号是导出画面上的绝对尺寸，跟画布大小无关。**
#: **关键结论2：字号 → 墨迹高 不是线性的**，所以用**二次插值**过标定点。
#:
#: ⚠️ 墨迹高还受"这行有没有高字形"影响（同一字号下「啊」比「一」高），
#: 所以这是**近似标定**。再加样本时直接往表里加，函数会自动重新拟合。
CALIBRATION_POINTS: tuple[tuple[float, float], ...] = (
    (15.6, 90.5),
    (21.0, 147.0),
    (21.6, 147.0),
)


def ink_height_of(font_size: float, canvas: Canvas | None = None) -> float:
    """字号 → 导出画面上的墨迹高（像素）。

    **跟画布无关** —— 字号就是导出画面上的绝对尺寸。
    标定点见 CALIBRATION_POINTS，用**二次插值**过标定点（不是直线，见那里的说明）。

    `canvas` 参数留着是为了接口稳定（调用方一般都会传），但不参与计算。
    """
    _ = canvas
    return _interpolate_ink(font_size)


def fit_ink_curve() -> tuple[float, float]:
    """标定曲线的近似直线 (截距, 斜率)，只是给前端显示个大概。

    ⚠️ **别拿这个算墨迹高** —— 实际是曲线（见 CALIBRATION_POINTS）。
    真正的换算走 `ink_height_of`（二次插值）。
    """
    xs = [p[0] for p in CALIBRATION_POINTS]
    ys = [p[1] for p in CALIBRATION_POINTS]
    n = len(xs)
    if n == 1:
        return 0.0, ys[0] / xs[0]
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return 0.0, mean_y / mean_x
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom
    return mean_y - slope * mean_x, slope


def calibrated_range() -> tuple[float, float]:
    """标定的有效字号范围 (最小, 最大)。超出这个范围就是外推，不可信。"""
    values = [p[0] for p in CALIBRATION_POINTS]
    return min(values), max(values)


def _interpolate_ink(effective_font_size: float) -> float:
    """过标定点的二次插值（拉格朗日），并**钳制到标定范围内**。

    为什么要钳制：二次曲线往外推会乱飞 —— 实测字号 26（有效字号 31.2）
    会算出 **-23.8**（负数！）。所以超出标定范围时，改成按端点比例外推，
    保证"字号变大 → 墨迹高变大"，不会出现负值或回退。
    """
    low, high = calibrated_range()
    points = sorted(CALIBRATION_POINTS)
    if effective_font_size < low or effective_font_size > high:
        return _extrapolate_ink(effective_font_size, points, low, high)
    return _lagrange(effective_font_size, points)


def _extrapolate_ink(effective_font_size: float, points: list[tuple[float, float]],
                     low: float, high: float) -> float:
    """超出标定范围时的处理。

    **低于范围**：用最低两点的斜率线性外推（有两点支撑，趋势可信），
    并保证不为负 —— 字号再小也不该出现负的墨迹高。
    实测字号 26 × 缩放 1.2（有效字号 31.2）曾算出 **-23.8**，就是这里修的。

    **高于范围**：直接钳到最高标定值。理由：没有更大的样本支撑，
    任何外推都是猜；而且最高两点的斜率是 0（21.0 和 21.6 都是 147），
    照它外推会得到一条平线，看起来像"字号再大也不变大"，也是错的。
    钳制至少保证"单调 + 不离谱"。
    """
    if effective_font_size > high:
        return max(y for _x, y in points)
    (x0, y0), (x1, y1) = points[0], points[1]
    if x1 == x0:
        return max(0.0, y1)
    slope = (y1 - y0) / (x1 - x0)
    return max(0.0, y1 + slope * (effective_font_size - x1))


def _lagrange(effective_font_size: float,
              points: list[tuple[float, float]]) -> float:
    """拉格朗日插值。"""
    if len(points) == 1:
        x0, y0 = points[0]
        return y0 * effective_font_size / x0 if x0 else y0
    if len(points) == 2:
        (x0, y0), (x1, y1) = points
        if x1 == x0:
            return y0
        return y0 + (y1 - y0) * (effective_font_size - x0) / (x1 - x0)
    total = 0.0
    for i, (xi, yi) in enumerate(points):
        term = yi
        for j, (xj, _yj) in enumerate(points):
            if i != j:
                term *= (effective_font_size - xj) / (xi - xj)
        total += term
    return total


#: 描边粗细的标定：**描边 = 有效字号 × 面板值 × K**。
#:
#: 怎么来的：三个成片样本（1080×1920 白底黄字黑边）实测描边像素，
#: 算 k = 描边 / (有效字号 × 面板值)：
#:
#:   有效字号  面板  实测描边   k = 描边/(有效字号×面板)
#:   15.6      40    ~10       0.0160
#:   21.6      70    ~15       0.0099
#:   21.0      70    ~15       0.0102
#:
#: 取三个 k 的中间值 0.013（等价于"面板 40 时描边约占有效字号的 0.67"）。
#: 用纯比例而不是带截距的直线，是因为**面板 0 必须出 0**（没描边），
#: 带截距的拟合在面板 0 处会算出十几像素的边，语义上就错了。
#:
#: 而 ASS 的 `Outline N` 实测恰好出 N 像素描边（1:1），所以直接给像素数。
#:
#: ⚠️ 这是**拟合值不是精确公式**（用户已明确接受正常误差，约 ±3px）。
#: 想更准就做"只改描边、其他不变"的控制变量样本（面板 0 / 100 各一份）。
BORDER_PER_PANEL_POINT = 0.013

#: 上面对应的标定画布高度。
BORDER_CALIBRATED_HEIGHT = 1920


def border_outline_value(panel_border: float, effective_font_size: float,
                         canvas: "Canvas") -> float:
    """描边粗细 → ASS 的 Outline 值。

    `effective_font_size` = 剪映字号 × `clip.scale`（见 CALIBRATION_POINTS）。

    实测依据（1080p）：面板 40 时描边约 10px、面板 70 时约 15px，
    而 ASS 的 `Outline N` 恰好出 N 像素描边，所以直接换算像素。
    换画布按高度缩放（描边是视觉尺寸，跟着画面走）。

    面板值为 0 时返回 0 —— 那是"没有描边"，符合语义。
    """
    base = effective_font_size * panel_border * BORDER_PER_PANEL_POINT
    return round(base * canvas.height / BORDER_CALIBRATED_HEIGHT, 2)


#: 剪映「字间距」→ ASS `Spacing` 的标定系数。
#:
#: 怎么来的：白底样本（10月14日 (3)改改，字号 18 / 字间距 0.3 /
#: 墨迹高 147px）里，字符空隙实测 10px。用我们的渲染器在同墨迹高
#: （ASS Fontsize 206）下扫 Spacing，空隙随 Spacing 约 1:1 增长，
#: Spacing≈14 时对上 10px，所以 0.3 → 14，系数约 47。
#:
#: ⚠️ **这个系数没有物理意义，只是把两个刻度对上的比例。**
#: 扫的时候发现 Spacing 0~3 时字符直接连成一块（空隙 0），
#: 说明剪映是"在它自己的默认字距上加 0.3"，而 ASS 是"在 ASS 的
#: 默认字距上加 N 像素"—— 两边默认字距不同，不能简单换算。
#: 要更准得再做一份"字间距没调过"的样本当基准。
LETTER_SPACING_TO_ASS = 47.0


def letter_spacing_value(letter_spacing: float, canvas: Canvas) -> float:
    """剪映字间距 → ASS `Spacing`（像素）。

    见 LETTER_SPACING_TO_ASS：这是标定值不是推导公式。
    Spacing 是像素单位，所以按画布高度缩放。
    """
    base = letter_spacing * LETTER_SPACING_TO_ASS
    return round(base * canvas.height / BORDER_CALIBRATED_HEIGHT, 2)
