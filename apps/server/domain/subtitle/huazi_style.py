"""花字样式表（数据结构）。

花字 = 剪映那种立体字幕：白字 + 黑描边 + 红体 + 蓝影，或黄渐变 + 深红 3D 边 + 白发光。
参数**全部来自剪映效果包**，这里只负责装数据；读文件在 `huazi_style_io.py`，
像素怎么栅格在 `infra/render/huazi.py`（依赖方向：domain 不碰 cv2/ffmpeg）。

一层一层描述：每层有自己的外扩量（scale，SDF 单位）和位移（offset，剪映自己的单位）。
为什么用这种"生数据"结构而不是建模成"描边/阴影"：剪映就是按层给的，
转成业务概念反而丢掉信息（比如第 2 层带 0.018 的横移，是为了让黑边往右露一点）。
"""

from dataclasses import dataclass, field

#: 着色器类花字：按 effect.frag 的 SDF 阈值逐层合成
SDF_KIND = "sdf"
#: 纯参数类花字：按 effectStyle.json 的填充/描边/阴影合成
TEXTSTYLE_KIND = "textstyle"
KINDS = (SDF_KIND, TEXTSTYLE_KIND)


@dataclass(frozen=True)
class HuaziGradient:
    """一条渐变：颜色 + 每个颜色的停靠点 + 两段过渡的中心。

    剪映的着色器最多三段色标（COLOR2/COLOR3），`percent1_2/percent2_3` 是两段过渡的中心点，
    位于两个色标的停靠点之间。`angle` 是剪映自己的角度（度）。
    """

    colors: tuple[str, ...]
    percents: tuple[float, ...]
    controls: tuple[float, ...] = ()
    angle: float = 0.0

    def solid(self) -> str:
        return self.colors[0]


@dataclass(frozen=True)
class HuaziOutline:
    """一层里的描边（剪映的一层最多三层描边，各自可以是纯色或渐变）。"""

    scale: float
    gradient: HuaziGradient


@dataclass(frozen=True)
class HuaziLayer:
    """花字的一层：外扩多少、往哪偏、什么颜色、要不要模糊。"""

    scale: float
    offset: tuple[float, float]
    color: str
    outline_scale: float = 0.0
    outline_color: str = "#000000"
    #: 这一层的模糊半径（× 字号）。0 = 不模糊。黑色阴影层靠它出"软边"，
    #: 数值是拿导出帧的像素剖面标定的（见 SDF_ACCEPTANCE.md §6）。
    blur_ratio: float = 0.0
    #: 主色渐变。不给就是纯色（用 `color`，老的两套走这条路）。
    gradient: HuaziGradient | None = None
    #: 这一层的描边。给了就按它逐层画（1~3 条），否则退化成一个 `outline_scale` 环。
    outlines: tuple[HuaziOutline, ...] = ()
    #: 边缘软化量（剪映 `smoothing`，SDF 单位）
    smoothing: float = 0.0
    #: 剪映的 `innerShadowEnabled`：把这一层的 alpha 按"位移后的距离场"再切一刀
    inner_shadow: bool = False
    #: 贴图层级 0~4：`>=1` 主色、`>=2` 描边 1、`>=3` 描边 2、`>=4` 描边 3 被打上贴图
    texture_level: int = 0
    #: 贴图文件（相对 texture_root；剪映素材不能进 git，放 workspace/assets/jianying_textures/huazi/）
    texture: str | None = None
    #: 这一层有没有"主色填充"。剪映有些层只给描边（比如第一套的白描边层），
    #: 没有 grad 的层就只画它的描边。
    has_fill: bool = True
    #: 贴图变换：剪映按每个字局部 UV 采样，这里先用"字形框 + 缩放/旋转"逼近，
    #: 比例和角度是拿基准帧标定的（见 HUAZI_HANDOFF §2）。
    texture_scale: float = 1.0
    texture_rotate: float = 0.0
    #: 贴图强度（0~1）：引擎按每字随机缩放采样，覆盖区对不齐时用它把纹理压淡/加深
    texture_strength: float = 1.0


@dataclass(frozen=True)
class HuaziStyle:
    """一套花字。`font` 是 domain/subtitle/fonts.py 里的字体标签。"""

    id: str
    name: str
    kind: str
    font: str
    layers: tuple[HuaziLayer, ...] = ()
    #: 坐标换算比例（× 字号），见 config/huazi_styles.json 的 note
    unit_ratio: float = 1.0
    offset_ratio: float = 1.0
    #: 渐变按"每个字形框"归一化时，墨迹在字形框里占的区间：
    #: v = gradient_offset + gradient_span × (墨迹内相对高度)。
    #: 引擎的字形四边形比墨迹高、且上留白更多（拿参考帧的颜色-高度曲线拟合出来的）。
    gradient_span: float = 1.0
    gradient_offset: float = 0.0
    #: 贴图的"每字偏移"列表（按字序循环）。引擎每个字有随机 uv 偏移（texcoord3/4），
    #: 这里用一组按参考帧标定的常量近似，让裂纹/光斑落在参考帧的位置上。
    texture_offsets: tuple[tuple[float, float], ...] = ()
    #: 纯参数类（黄底）的原始参数，原样透传给栅格器
    params: dict = field(default_factory=dict)

    def options(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind}


@dataclass(frozen=True)
class HuaziCatalog:
    """全部可用花字。空表 = 这个功能不启用（老工程画面一个字都不变）。"""

    styles: tuple[HuaziStyle, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not self.styles

    def has(self, style_id: str) -> bool:
        return any(style.id == style_id for style in self.styles)

    def get(self, style_id: str) -> HuaziStyle:
        for style in self.styles:
            if style.id == style_id:
                return style
        names = "、".join(style.id for style in self.styles) or "（没有配置花字样式）"
        raise ValueError(f"没有这个花字样式：{style_id}。可用的有：{names}")

    def list_options(self) -> list[dict]:
        return [style.options() for style in self.styles]
