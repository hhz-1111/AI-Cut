"""字幕预览接口的入参/出参（给前端 JASSUB 用）。

和保存时间轴不同：这里收的是**编辑器里还没保存的草稿**（字幕行 + 样式 + 动画），
后端只算不存，返回 ASS 文本。这样拖滑杆/改动画时预览能立刻跟上，不依赖自动保存。
"""

from pydantic import BaseModel, Field


class PreviewCanvas(BaseModel):
    """画布尺寸（像素）。ASS 的 PlayResX/Y 就是它。"""

    w: int = Field(default=1080, gt=0)
    h: int = Field(default=1920, gt=0)


class PreviewSubtitlesRequest(BaseModel):
    """一份草稿字幕。

    subtitles 的形状和时间轴里的 `subtitles` 完全一样：
    `{enabled, lines, style, animation}` —— 前端不用另造一套字段。
    """

    subtitles: dict = Field(default_factory=dict)
    canvas: PreviewCanvas = Field(default_factory=PreviewCanvas)
    fps: str = "30"
    #: 播放头秒数（可选）：预览只先烘附近的整行特效，其余行先留在 ASS
    playhead_sec: float | None = None
    #: 空镜区间（半开帧区间 `[[start, end], ...]`）：给了就按出片规则只保留
    #: 与区间有交的行；空 = 兼容旧调用（无空镜 → 整轨保留）
    broll_ranges: list[list[int]] = Field(default_factory=list)
    #: 数字人成片工程：字幕整轨可见，不做空镜过滤
    digital_track: bool = False


class PreviewTexture(BaseModel):
    """一行字幕的剪映粒子贴图（画布像素；帧序号由前端按时间算）。"""

    texture: str
    frames: int
    start_sec: float
    end_sec: float
    #: 定格图（整行 PNG）的位置和大小
    x: int = 0
    y: int = 0
    w: int
    h: int
    #: 动画帧的裁切区域（和定格图不是同一块）
    frame_x: int = 0
    frame_y: int = 0
    frame_w: int = 0
    frame_h: int = 0
    #: 帧地址模板，把 {index} 换成 0..frames-1
    frame_url: str


class PreviewHuaziAnim(BaseModel):
    """带动画的花字：入场动画段的烘焙帧序列 + 播完后的定格帧。"""

    start_sec: float
    end_sec: float
    fps: float
    frame_count: int
    #: 帧地址模板，`{index}` 换成帧号
    frame_url: str
    still_url: str
    #: 定格图（整行 PNG）的位置和大小
    x: int = 0
    y: int = 0
    w: int
    h: int
    #: 动画帧的裁切区域（和定格图不是同一块）
    frame_x: int = 0
    frame_y: int = 0
    frame_w: int = 0
    frame_h: int = 0


class PreviewHuaziGl(BaseModel):
    """动画花字的 WebGL 材料（只有请求 `?gl=1` 且材料就绪时才给）。

    渲染分辨率 = 烘焙帧的裁切区域原生大小；每帧数据在 `motions_url` 里（绘制顺序的
    字图 quad 列表），前端只负责画四边形，不重算曲线。
    """

    key: str
    #: 裁切区域尺寸（GL 渲染目标分辨率，和 baked 帧一致）
    canvas: list[int]
    #: 裁切区域在工程画布里的位置（和 anim.frame_x/y 同源）
    left: int
    top: int
    frame_count: int
    #: 每帧 quad 列表（含字图文件清单）的地址
    motions_url: str


class PreviewHuazi(BaseModel):
    """一行字幕的花字图（静态是整画布 PNG；带动画时按 `anim` 逐帧画）。"""

    style: str
    text: str
    start_sec: float
    end_sec: float
    w: int
    h: int
    #: 整画布 PNG 地址（图里已经带好位置，前端按画布缩放贴上去）
    image_url: str
    #: 带动画时才有：动画段的帧序列信息
    anim: PreviewHuaziAnim | None = None
    #: WebGL 材料（只有 `?gl=1` 且材料就绪才有）；静态花字永远 null
    gl: PreviewHuaziGl | None = None


class PreviewEffectAnim(BaseModel):
    """整行特效的动画段：帧序列 + 播完后的定格图（同一裁切块）。"""

    start_sec: float
    end_sec: float
    fps: float
    frame_count: int
    frame_url: str
    still_url: str
    #: 非均匀采样时每帧相对动画起点的秒数（没有 = 按 fps 均匀取）
    frame_times: list[float] | None = None
    x: int = 0
    y: int = 0
    w: int
    h: int
    frame_x: int = 0
    frame_y: int = 0
    frame_w: int = 0
    frame_h: int = 0


class PreviewEffectGl(BaseModel):
    """snow 行的 WebGL 材质材料（只有请求 `?gl=1` 且材料就绪时才给）。

    渲染分辨率是预览烘焙画布（540/720/1080 三档，1080=工程画布），前端放大到手机尺寸显示；
    每帧标量在 `scalars_url` 里（TS `SnowParams` 的形状），前端只缩放覆盖、不重算曲线。
    """

    key: str
    canvas: list[int]
    roi: list[int]
    frame_count: int
    #: 文字层图地址模板，`{index}` 换成帧号（ROI 裁剪、直通 alpha PNG）
    frame_url: str
    #: 每帧材质标量 JSON 的地址
    scalars_url: str
    #: 雪花粒子层地址模板（整画布直通 alpha PNG；`{index}` 换成帧号）。
    #: 非空 = 材料里带粒子，前端必须在材质之后合成；空 = 旧材料/无粒子（不该出现）
    particle_url: str = ""


class PreviewEffect(BaseModel):
    """整行特效行（金粉飘落 / 冰雪飘动）：整行由烘焙帧负责。"""

    effect: str
    text: str
    start_sec: float
    end_sec: float
    w: int
    h: int
    #: 定格图地址（帧序列同目录的 still.png）
    image_url: str
    anim: PreviewEffectAnim | None = None
    #: WebGL 材质材料；null = 这次不走 GL（没请求 gl、材料还没好、或这行不支持）
    gl: PreviewEffectGl | None = None


class PreviewSubtitlesResponse(BaseModel):
    ass: str
    #: 不致命的提醒（预设表没配、动画时长被夹短之类），前端可以忽略
    warnings: list[str] = Field(default_factory=list)
    #: 金粉/冰雪的贴图位置（预览时叠在画面上；没有贴图素材就是空）
    textures: list[PreviewTexture] = Field(default_factory=list)
    #: 花字行的图（栅格器不可用时为空，那几行退回 ASS 文字）
    huazi: list[PreviewHuazi] = Field(default_factory=list)
    #: 还有花字在后台栅格：前端过一会儿再拉一次（这些行暂时留在 ASS 里）
    huazi_pending: bool = False
    #: 整行特效行（金粉/冰雪）：给了说明这些行不烧 ASS，改叠烘焙帧
    effects: list[PreviewEffect] = Field(default_factory=list)
    #: 还有整行特效在后台烘：前端过一会儿再拉一次（这些行暂时留在 ASS 里）
    effects_pending: bool = False
    #: 还有 GL 材质在后台生成：前端过一会儿再拉一次（这一轮先画 2D 烘焙帧）
    gl_pending: bool = False
