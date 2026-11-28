"""整行特效（金粉飘落 / 冰雪飘动）的施工单结构。

为什么单独一个文件：从 `models.py` 拆出来是为了避开 300 行红线；而且"整行特效"
和普通字幕叠加件不是一回事 —— 它接管整条字幕行的文字层，几何、帧数、字体都要带齐。

纯数据结构，不碰文件、不碰 ffmpeg；裁切框和逐帧合成在 infra 里算。
"""

from dataclasses import dataclass

from ..subtitle.style import SubtitleStyle
from .overlay_models import HuaziOverlaySpec


@dataclass(frozen=True)
class RowEffectSpec:
    """一行要按剪映参数逐帧烘焙的字幕。

    文字层有两种来源：
      · `huazi` 为空 → 普通字幕，烘焙器用 libass 把这一行画成透明图；
      · `huazi` 非空 → 花字行，文字层就是花字 PNG（描边/立体边都在图里）。
    """

    id: str
    #: `config/text_effects.json` 里的特效 id（"gold" / "snow"）
    effect_id: str
    text: str
    start_frame: int
    end_frame: int
    #: 入场动画的帧数（已经在 `fit_to_line` 里夹进这一行放得下的范围）
    anim_frames: int
    canvas_w: int
    canvas_h: int
    #: 这一行解析后的完整样式（字体/字高/颜色/描边/阴影/位置都用它）
    style: SubtitleStyle
    #: 文字层画布上的中心（像素）和字墨迹高（像素）
    x: int
    y: int
    ink_height: float
    #: 花字行：文字层是这张花字图；普通行为 None
    huazi: HuaziOverlaySpec | None = None
    #: 逐字覆盖（颜色/描边/字号/选字透明）：文字层栅格时按它上色（审计 P1-4）
    highlight: tuple[dict, ...] = ()
    #: 只给预览用：非均匀的 progress 列表（帧数 = len）。出片不填，按 anim_frames 等距。
    #: 预览采样时用它"前面稀、最后 30% 一帧不落"，否则辉光结尾会被采样跳帧切成硬切。
    preview_progress: tuple[float, ...] | None = None

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class RowEffectFrameOverlay:
    """整行特效的动画段：烘焙好的帧序列（带 alpha 的视频）。

    动画播完后靠 overlay 的 `eof_action=repeat` 停在最后一帧，
    所以**不需要**再单独给一张静止图。
    """

    id: str
    start_frame: int
    end_frame: int
    left: int
    top: int
