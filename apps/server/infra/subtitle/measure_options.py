"""字幕量测的可调阈值。

单独一个文件：这些阈值既被"全片样式"用，也被"逐行量测"用；放在某个实现文件里
会让那个文件同时有"算法"和"一长串参数"两件事。配置项都从 `config/style_probe`
覆盖，代码里不留魔法数。
"""

from dataclasses import dataclass, fields, replace

from ...domain.subtitle.fonts import DEFAULT_FONT


@dataclass(frozen=True)
class MeasureOptions:
    """量测阈值。默认值拿 720p 样片标定过，可按片子覆盖（config/style_probe）。"""

    #: 字幕带（占画面高度的比例）。不能扫到最底：那行免责小字会被当成字幕。
    band_top: float = 0.62
    band_bottom: float = 0.88
    #: 颜色直方图
    color_step: int = 16
    color_candidates: int = 16
    min_color_pixels: int = 80
    color_tolerance: int = 28
    background_distance: float = 80.0
    #: 黑边判定阈值：三个通道都低于它算描边像素。
    dark_level: int = 80
    #: 亮色候选只保留"贴着黑边"的那部分：白字压白背景时，背景的白会被剔掉。
    fill_outline_pad: int = 4
    #: 文字形状
    min_ink_ratio: float = 0.015
    max_ink_ratio: float = 0.10
    min_width_ratio: float = 0.06
    min_center_y: float = 0.45
    max_center_y: float = 0.84
    min_density: float = 0.15
    max_density: float = 0.70
    min_segments: int = 2
    row_gap_px: int = 4
    #: 亮色加分：深色候选多半是描边/阴影，不是填充
    bright_bonus: float = 0.2
    #: 第一遍就信的候选门槛：够亮、分够高；不够就走第二遍（贴黑边筛字）
    min_primary_luminance: float = 0.55
    min_primary_score: float = 0.70
    #: 收边阈值：一行/一列里的填充像素占比低于它就当背景碎点裁掉
    column_trim_ratio: float = 0.15
    row_trim_ratio: float = 0.01
    outline_pad_ratio: float = 0.008
    min_outline_ratio: float = 0.05
    #: 参考渲染也画一圈描边：原片字有黑边会吃掉填充边界，参考帧不画字会偏胖、字号偏小。
    reference_outline_pct: float = 0.4297
    #: 压缩补偿：编解码/彩度抽样吃掉填充边缘 1~2px，不补字号会系统性偏小 2~5%。
    compression_bias_ratio: float = 0.02
    #: 纯色判断：填充色要够亮。暗红/纹理那类多色字（剪映花字）亮度低，直接不算纯色
    min_fill_luminance: float = 0.5
    #: 纯色判断：本帧填充密度 / 参考渲染填充密度 的允许区间
    min_fill_match: float = 0.55
    max_fill_match: float = 1.90
    #: 样本与回归
    font: str = DEFAULT_FONT
    #: 字体识别：挑几行、每行多长、几行起才敢认
    font_match_rows: int = 10
    font_match_min_rows: int = 2
    font_match_min_chars: int = 3
    font_match_max_chars: int = 10
    #: 字体识别：最高分低于它 / 跟第二名差不到 margin 就不改字体，回退默认
    font_match_min_score: float = 0.55
    font_match_margin: float = 0.02
    #: 领先这么多时 confidence 给满
    font_match_margin_full: float = 0.10
    #: 一行的最高分低于它就是"文案/掩码对不上"，不参与投票
    font_match_row_floor: float = 0.6
    sample_limit: int = 5
    #: 逐行量测最多抽几行（rebuild/自动出片要覆盖全片字幕）
    line_sample_limit: int = 40
    #: 两个颜色差多少以内算同一组（压缩噪声）
    color_merge_distance: float = 40.0
    min_text_chars: int = 2
    max_text_chars: int = 40
    layout_min_samples: int = 3
    max_scale_spread: float = 0.30
    #: 逐行量测时，字宽回归只收"跟中位数差这么多"的行（比单样式宽）
    layout_scale_spread: float = 0.20
    #: 逐行量测里，字宽差到这个倍数之外的行肯定是量歪了
    outlier_scale_low: float = 0.5
    outlier_scale_high: float = 1.6
    max_residual: float = 0.10
    spacing_min_pct: float = -5.0
    spacing_max_pct: float = 10.0
    frame_timeout_sec: float = 30.0
    #: 稳定帧：每条 caption 在这些位置（占时长的比例）抽帧，并夹在 end-2 以内
    stable_frame_ratios: tuple = (0.10, 0.25, 0.45, 0.60, 0.75, 0.90)
    #: 连续两帧"显示完全"的判定：高差/宽差/颜色距离
    stable_height_tolerance: float = 0.05
    stable_width_tolerance: float = 0.08
    stable_color_distance: float = 40.0
    #: 逐行字宽/字距合理范围。超出说明是动画中间帧/量歪，不写 override
    line_width_scale_min: float = 0.65
    line_width_scale_max: float = 1.35
    line_spacing_min_pct: float = -2.5
    line_spacing_max_pct: float = 5.0

    @classmethod
    def from_dict(cls, data: dict | None) -> "MeasureOptions":
        """配置里给了就覆盖默认；不认识的字段忽略（配置可以比代码新/旧）。"""
        known = {item.name for item in fields(cls)}
        picked = {key: value for key, value in (data or {}).items() if key in known}
        return replace(cls(), **picked)
