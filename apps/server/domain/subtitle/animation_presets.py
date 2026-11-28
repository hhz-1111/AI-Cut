"""动画预设的**数据结构**：一张表长什么样、怎么查。

表的读取和校验在 `animation_preset_io.py`（文件里会有大量报错话术，跟
数据定义放一起会把文件撑到 300 行以上，AGENTS.md 不允许）。

预设只描述"画面怎么动"（关键帧 + 缓动），**不含任何 ASS 标签** ——
标签怎么生成在 `animation_tags.py`。这样以后换渲染引擎，这张表还能用。

轨道含义（都是**相对量**，跟字号、画布无关）：

    alpha    0~1        透明度，0 = 全透明
    scale    倍数       缩放，1 = 原大
    move_x   字高倍数   水平位移，正 = 向右
    move_y   字高倍数   垂直位移，正 = 向下
    blur     像素       模糊半径（基准画布 1080×1920 上的像素）
    clip     0~1        擦除进度，方向看 `clip_direction`（ltr/btt/rtl/ttb）

每条轨道：第一帧必须 `at=0`，最后一帧必须 `at=1`；中间帧的 `ease` 是
**从这一帧到下一帧**用的三次贝塞尔控制点（跟 CSS `cubic-bezier` 同一套数），
不写就是匀速。贝塞尔的 y 允许超过 1 —— 那是"冲过头再回来"，回弹动画靠它。

有些动画天生是**逐字**的（波浪弹入、跃进）：整句一起动会很怪。这种预设写
`per_char`，渲染时把每个字拆成独立事件，各自按同样的曲线、错开时间起步。
"""

from dataclasses import dataclass, field
from fractions import Fraction

from .animation_spec import DEFAULT_SEC, AnimationPolicy, AnimationSpec

#: 擦除方向的默认值
DEFAULT_CLIP_DIRECTION = "ltr"


@dataclass(frozen=True)
class TrackKey:
    """一个关键帧：在动画的第 `at`（0~1）处，这个属性是 `value`。"""

    at: float
    value: float
    #: 从这一帧到下一帧的缓动（三次贝塞尔控制点）；None = 匀速
    ease: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class PerChar:
    """逐字动画的两条节奏参数（都是占总时长的比例）。

    - `char_ratio`：每个字自己动多久（占整体时长）
    - `spread`：每个字的起步时间铺开多久（占整体时长）

    例：波浪弹入 = 每个字动 50%、起步铺开 50%，一个字接一个字起跳。
    """

    char_ratio: float = 0.5
    spread: float = 0.5


@dataclass(frozen=True)
class ParticleSpec:
    """粒子层参数（金粉飘落 / 冰雪飘动用）。

    剪映那边是贴图序列帧，libass 播不了，这里用"小菱形 + 下落"近似：
    数量别太多（滤镜图会长），颜色用 ASS 的 `&HBBGGRR` 写法。
    """

    count: int = 16
    #: 粒子大小（占字高的比例）
    size: float = 0.07
    color: str = "&H00FFFFFF&"
    #: 模糊半径（像素），金粉要一点辉光
    blur: int = 1
    #: 下落距离（字高倍数）
    fall: float = 2.2
    #: 横向散布（占字宽比例，0 = 只落在字中间）
    drift: float = 0.6
    seed: int = 7
    #: 粒子分几层（剪映原包是 3 层：大小/速度/方向各不同）
    layers: int = 1
    #: 形状：diamond（金粉）/ star（雪花）
    shape: str = "diamond"
    #: True = 粒子从"扫过文字的光头"处喷出来（金粉/冰雪原版就是这样）
    from_head: bool = False
    #: 拖尾偏向（字高倍数，负 = 往光头后面拖）
    trail: float = 0.0


@dataclass(frozen=True)
class TextureRef:
    """剪映粒子序列贴图（本机素材，不进仓库）。

    `name` 是素材目录名（`workspace/assets/jianying_textures/<name>`），
    `pattern` 是帧文件名模板，`frames` 是总帧数。导出时按这行动画的时长
    把整段序列播完，叠到文字上。
    """

    name: str
    frames: int
    pattern: str = "LZ_%05d.png"
    #: 贴图相对文字宽度的放大（剪映 Lua 里是 1.3）
    scale: float = 1.3
    #: 序列帧的宽/高（金粉 512×512 = 1.0，冰雪 960×384 = 2.5）
    aspect: float = 1.0
    #: 每个字淡入占动画时长的比例（剪映是粒子扫过、字慢慢显出来，不是硬裁）
    fade: float = 0.22
    #: 字刚出现时的模糊像素（冰雪是"从雾里化出来"，比金粉糊；0 = 不糊）
    text_blur: float = 0.0
    #: 贴图相对文字中心的位置微调（占 box 宽/高的比例；剪映精灵锚点不在正中）
    offset_x: float = 0.0
    offset_y: float = 0.0
    #: 贴图本身的柔光半径（高斯 sigma；冰雪的雪花带大光晕）
    blur: float = 0.0


@dataclass(frozen=True)
class HeadSpec:
    """扫光的光头：一个带模糊的圆形光斑，从左往右扫过文字。

    剪映原版这两个动画是"粒子团扫过去、字跟着被揭开"，不是普通淡入。
    `alpha` 用 ASS 的写法（00 = 不透明，FF = 全透明）。
    """

    color: str = "&H0000D7FF&"
    #: 光斑半径（占字高倍数）
    size: float = 2.0
    blur: int = 14
    alpha: int = 64
    #: 扫过文字占动画时长的比例（0.65 = 前 65% 扫完）
    window: float = 0.65


@dataclass(frozen=True)
class GlowSpec:
    """文字辉光（金粉飘落用）：在字后面再画一层放大、模糊、带颜色的字。

    libass 没有真辉光，用"同一行字的第二个事件 + `\\blur` + 金色"近似；
    图层 0，垫在正常文字下面。
    """

    color: str = "&H0000D7FF&"
    #: 模糊半径（像素）
    blur: int = 8
    #: 描边宽度（像素），给辉光一点厚度
    border: int = 3


@dataclass(frozen=True)
class AnimationPreset:
    """一套入场动画。"""

    id: str
    name: str
    #: 剪映里对应的名字（草稿读出来的就是这些，用来做映射）
    jianying: tuple[str, ...] = ()
    default_sec: Fraction = DEFAULT_SEC
    #: 这个预设的默认上限（旧口径的展示信息）。新口径动画最长只受这一行帧数
    #: 限制，`fit_to_line` 不再读它；保留是为了预设表和界面接口不突然少字段。
    max_sec: Fraction | None = None
    clip_direction: str = DEFAULT_CLIP_DIRECTION
    #: 非空 = 逐字动画
    per_char: PerChar | None = None
    #: 打字机式"一个字一个字蹦出来"：每个字在自己的时刻直接出现，不做淡入/擦除。
    #: 和 `per_char` 不是一回事：逐字是"每个字各自做动作"，reveal 是"到点就出现"。
    char_reveal: bool = False
    #: 逐字动画里每个字的初始倾斜角（度，负 = 逆时针）；冰雪飘动用
    char_rotate: float = 0.0
    #: 文字辉光（金粉飘落）；None = 不画
    glow: GlowSpec | None = None
    #: 扫光光头（金粉/冰雪原版的"粒子团扫过"）；None = 不画
    head: HeadSpec | None = None
    #: 剪映粒子序列贴图（本机素材）；None = 纯 ASS 矢量近似
    texture: TextureRef | None = None
    #: 非空 = 这一行额外带一层粒子（金粉飘落 / 冰雪飘动）
    particles: ParticleSpec | None = None
    #: 非空 = 这行的"文字层"由整行特效烘焙接管（金粉/冰雪的真实参数见
    #: `config/text_effects.json`）。空串 = 老行为：ASS 标签 + 贴图 overlay。
    effect: str = ""
    #: 动画面板卡片的真实预览条帧数（>0 时前端按 /subtitle-animations/<id>/preview.png 播放）；
    #: 只有整行特效预设（金粉/冰雪）有，旧的 CSS 近似预览不再用
    preview_frames: int = 0
    tracks: dict[str, tuple[TrackKey, ...]] = field(default_factory=dict)

    def has(self, track: str) -> bool:
        return track in self.tracks

    @property
    def is_per_char(self) -> bool:
        return self.per_char is not None


@dataclass(frozen=True)
class AnimationCatalog:
    """整张预设表 + 时长策略。空表表示"这次不加动画"。"""

    presets: tuple[AnimationPreset, ...] = ()
    policy: AnimationPolicy = AnimationPolicy()

    @property
    def is_empty(self) -> bool:
        return not self.presets

    def options(self) -> list[dict]:
        """给界面下拉用。轨道名给前端判断"这个预设要不要算文字宽度"。"""
        return [
            {
                "id": preset.id,
                "name": preset.name,
                "default_sec": round(float(preset.default_sec), 3),
                "max_sec": round(float(preset.max_sec or self.policy.max_sec), 3),
                "per_char": preset.is_per_char,
                "char_reveal": preset.char_reveal,
                "tracks": sorted(preset.tracks),
            }
            for preset in self.presets
        ]

    def to_dict(self) -> dict:
        """整张表给前端：下拉和预览共用一份（预览要按同样的关键帧算样式）。"""
        return {
            "policy": self.policy.as_dict(),
            "presets": [_preset_dict(preset) for preset in self.presets],
        }

    def get(self, preset_id: str) -> AnimationPreset:
        """按 id 取；不认识就报清楚有哪些可用的。"""
        for preset in self.presets:
            if preset.id == preset_id:
                return preset
        raise ValueError(f"不认识的动画预设「{preset_id}」。可用的有：{self._names()}")

    def by_name(self, name: str) -> AnimationPreset | None:
        """按中文名（或剪映里的名字）找，找不到返回 None。"""
        for preset in self.presets:
            if name == preset.name or name in preset.jianying:
                return preset
        return None

    def resolve(self, animation: AnimationSpec) -> AnimationPreset | None:
        """把 spec 解析成预设；没开动画返回 None。"""
        if animation.is_none:
            return None
        return self.get(animation.preset)

    def _names(self) -> str:
        return "、".join(preset.name for preset in self.presets) or "（空）"


def _preset_dict(preset: AnimationPreset) -> dict:
    """一套预设转成 JSON（关键帧和缓动原样给，前端按同一套数学算预览）。"""
    return {
        "id": preset.id,
        "name": preset.name,
        "jianying": list(preset.jianying),
        "default_sec": round(float(preset.default_sec), 3),
        "max_sec": None if preset.max_sec is None else round(float(preset.max_sec), 3),
        "clip_direction": preset.clip_direction,
        "char_reveal": preset.char_reveal,
        "char_rotate": preset.char_rotate,
        "effect": preset.effect,
        "preview_frames": preset.preview_frames,
        "glow": (None if preset.glow is None else {
            "color": preset.glow.color,
            "blur": preset.glow.blur,
            "border": preset.glow.border,
        }),
        "head": (None if preset.head is None else {
            "color": preset.head.color,
            "size": preset.head.size,
            "blur": preset.head.blur,
            "alpha": preset.head.alpha,
            "window": preset.head.window,
        }),
        "texture": (None if preset.texture is None else {
            "name": preset.texture.name,
            "frames": preset.texture.frames,
            "pattern": preset.texture.pattern,
            "scale": preset.texture.scale,
            "aspect": preset.texture.aspect,
            "fade": preset.texture.fade,
            "text_blur": preset.texture.text_blur,
            "offset_x": preset.texture.offset_x,
            "offset_y": preset.texture.offset_y,
            "blur": preset.texture.blur,
        }),
        "particles": (None if preset.particles is None else {
            "count": preset.particles.count,
            "size": preset.particles.size,
            "color": preset.particles.color,
            "blur": preset.particles.blur,
            "fall": preset.particles.fall,
            "drift": preset.particles.drift,
            "seed": preset.particles.seed,
            "layers": preset.particles.layers,
            "shape": preset.particles.shape,
            "from_head": preset.particles.from_head,
            "trail": preset.particles.trail,
        }),
        "per_char": (None if preset.per_char is None else {
            "char_ratio": preset.per_char.char_ratio,
            "spread": preset.per_char.spread,
        }),
        "tracks": {
            track: [
                {"at": key.at, "value": key.value,
                 **({"ease": list(key.ease)} if key.ease else {})}
                for key in keys
            ]
            for track, keys in preset.tracks.items()
        },
    }
