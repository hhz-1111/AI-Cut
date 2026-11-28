"""把从草稿读出来的「剪映参数」变成渲染用的 SubtitleStyle。

**为什么要单独一层**：剪映的参数和渲染参数口径完全不同，直接接会错：

    剪映口径                          渲染口径（SubtitleStyle）
    字号 13（剪映自己的刻度）    →     size = 墨迹高像素（基准画布 1080x1920）
    transform_y -0.52（半画布高）→     y = 文字中心像素
    描边 面板 UI 40              →     outline_width = 像素
    颜色 #RRGGBB                 →     颜色 #RRGGBB（这个一样）

所以换算集中在这一处，别再散到别的地方。

⚠️ **画布口径**：草稿的墨迹高是在**导出画布**上算出来的，
而 SubtitleStyle 的 size 是**基准画布**上的像素。两份样本的导出画布
正好就是 1080×1920（= 基准画布），所以这里的换算是乘以
基准高/导出高。换分辨率导出时这个比例会自动起作用。
"""

from .draft_units import Canvas
from .style import OPAQUE, SubtitleStyle
from .style_params import SubtitleStyleParams

#: 基准画布高度（SubtitleStyle 的口径）。跟着 metrics.py 走。
from .metrics import REFERENCE_HEIGHT
from .draft_units import ui_border_width


def style_from_draft(params: SubtitleStyleParams, canvas: Canvas,
                     font_internal: str | None = None) -> SubtitleStyle:
    """草稿参数 + 导出画布 → 渲染样式。

    `canvas` 要填**导出画布**（草稿参数是在那个画布上量出来的）。
    `font_internal` 是把剪映字体名翻成 libass 内部名的结果；
    不传就用原名（名字对不上会 fallback 到默认字体，所以要留意）。

    位置用 ASS 的 {\\an5} 正中锚点，所以 x/y 就是文字中心，
    跟 position_of 算出来的中心坐标语义一致。

    这里**不设颜色到行**：草稿里每行颜色可能不同（重点字换色），
    行颜色由 ass_writer 的逐行标签处理，别在这里统一掉。
    """
    scaled = params.scaled_for(canvas)
    factor = REFERENCE_HEIGHT / canvas.height
    return SubtitleStyle(
        font=font_internal or params.font,
        size=scaled["ink_height"] * factor,
        x=scaled["x"] * factor,
        y=scaled["y"] * factor,
        primary_color=params.text_color,
        outline_color=params.border_color,
        outline_width=scaled["outline"] * factor,
        width_scale=params.clip_scale,
        # ⚠️ 这里是双重口径，别搞混：
        #   params.letter_spacing 是**剪映面板上的值**（0.3 那种，给前端编辑）
        #   SubtitleStyle.letter_spacing 是**基准画布上的 ASS 像素值**
        #     （scaled_values 会再乘一次画布 factor）
        # 所以先换成基准画布的 ASS 像素（scaled["letter_spacing"]），
        # 不能直接传剪映值，也不能再乘 factor。
        letter_spacing=scaled["letter_spacing"],
        shadow_depth=params.shadow_distance,
    )


def params_from_draft(draft_style, font_label: str | None = None
                      ) -> SubtitleStyleParams:
    """从草稿读到的样式 → 前端参数（剪映口径，可编辑）。

    这就是**存进配置文件的那份**。为什么存剪映口径而不是像素：
      · 跟剪映面板上的数字一一对应，用户一看就懂、能手改
      · 无歧义（`transform_y -0.52` 在任何分辨率下都是同一个含义）
      · 将来 UI 上的滑杆直接读写这些字段

    `draft_style` 是 infra 层读出来的 SubtitleStyle（草稿组里的那个）。
    `font_label` 是我们库里的字体标签；给不出来就用剪映名原样存
    （将来 UI 上让用户选一个）。
    """
    return SubtitleStyleParams(
        font=font_label or draft_style.font_name,
        font_size=draft_style.font_size,
        text_color=draft_style.text_color,
        border_color=draft_style.border_color,
        border_width=ui_border_width(draft_style.border_width),
        shadow_distance=draft_style.shadow_distance,
        shadow_alpha=draft_style.shadow_alpha * 100.0,
        shadow_color=draft_style.shadow_color,
        transform_x=draft_style.transform_x,
        transform_y=draft_style.transform_y,
        letter_spacing=draft_style.letter_spacing,
        clip_scale=draft_style.scale,
    )


__all__ = ["OPAQUE", "params_from_draft", "style_from_draft"]
