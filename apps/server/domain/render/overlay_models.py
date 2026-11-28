"""施工单里的"叠加件"结构：粒子贴图 / 花字 / 花字动画段。

从 `models.py` 搬出来的：RenderPlan 又要加"整行特效"两路条目，
不搬就顶到 AGENTS.md 的 300 行红线（`models.py` 原来 294 行）。

这里只放冻结的数据结构，几何换算在各自的 layout 模块。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class TextureOverlaySpec:
    """一行字幕的粒子贴图 overlay（剪映序列帧，本机自用素材）。

    导出时把整段序列按这行动画的时长播完，缩放到 box 叠在文字上。
    文件路径不进施工单（和 Material 一样），由调用方按 id 放路径表。
    """

    id: str
    texture: str
    pattern: str
    sequence_frames: int
    start_frame: int
    end_frame: int
    x: int
    y: int
    width: int
    height: int
    blur: float = 0.0

    @property
    def frame_count(self) -> int:
        return max(1, self.end_frame - self.start_frame)


@dataclass(frozen=True)
class HuaziOverlaySpec:
    """一行字幕的花字 PNG（整画布透明图，只在它自己的时段显示）。

    和角标一样，文件路径不进施工单：PNG 由调用方按 id 放进路径表
    （花字图是现场栅格出来的，domain 不该知道缓存目录在哪）。
    """

    id: str
    style_id: str
    text: str
    start_frame: int
    end_frame: int
    ink_height: float
    x: int
    y: int
    canvas_w: int
    canvas_h: int
    #: 字体标签（跟这一行字幕的字体走，默认特黑体）
    font: str = "特黑体"
    #: 入场动画：（预设 id, 已定帧数）。有动画的花字行会走逐字栅格 + 烘焙帧序列。
    animation_preset: str = ""
    animation_frames: int = 0
    #: 行样式的横向缩放（ASS 的 ScaleX）和字距（画布像素，正 = 拉开）
    width_scale: float = 1.0
    letter_spacing: float = 0.0
    #: 叠放位置（左上角，画布像素）。整画布图是 0,0；逐字烘焙的裁切图按裁切偏移放。
    left: int = 0
    top: int = 0
    #: 这条花字来自哪一行字幕（预览 pending 时要退回 ASS 显示）。
    line_id: str = ""

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class HuaziFrameOverlay:
    """带动画的花字行：烘焙好的帧序列（带 alpha 的视频），只在入场动画那几秒显示。

    动画播完后由一条静止花字（`HuaziOverlaySpec`，用最后一帧）接着显示，
    所以这里只盖动画段，帧序列进滤镜图就是一路 overlay，不用写时间表达式。
    """

    id: str
    start_frame: int
    end_frame: int
    left: int
    top: int
