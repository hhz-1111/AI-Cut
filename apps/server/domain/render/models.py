"""要渲染成什么样的施工单。

为什么这份结构放在 domain：它只描述"成片长什么样"（画布多大、哪几帧换空镜、
字幕烧在哪），一个字都不提滤镜图、编码器、ffmpeg。具体怎么实现是 infra 的事，
见 infra/render/graph.py。放这边有三个好处：
  · domain 的"时间轴 → 施工单"转换器不用反过来 import infra，依赖方向不倒流
  · 将来换渲染引擎（Remotion 之类），它也得看懂同一张单子
  · 几何计算是纯函数，能单独测，不用碰 ffmpeg

和 Timeline 分开是有意的：Timeline 是"编辑时的全量状态"，这里只保留渲染真正
需要的东西。渲染器不该知道分类、置信度这些。
"""

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from ..timeline.clips import Clip
from ..timeline.timecode import frame_to_sec
from .effect_models import RowEffectFrameOverlay, RowEffectSpec
from .overlay_models import HuaziFrameOverlay, HuaziOverlaySpec, TextureOverlaySpec

# 画面适配方式
COVER_CROP = "cover_crop"            # 填满画面，裁掉多余部分（模式A强制用这个）
CONTAIN_LETTERBOX = "contain_letterbox"  # 完整显示，上下补边
BLUR_BG = "blur_bg"                  # 底层放大模糊，上层完整显示
SOLID_BG = "solid_bg"                # 底层纯色，上层完整显示

FIT_MODES = (COVER_CROP, CONTAIN_LETTERBOX, BLUR_BG, SOLID_BG)

# 素材比区间短时，最多允许循环几次。再多就明显看出重复了。
MAX_LOOP_TIMES = 2


@dataclass(frozen=True)
class Canvas:
    width: int
    height: int
    background: str = "black"


def material_key(asset_id: str, start_frame: int) -> str:
    """施工单里的素材键：同一个文件的**不同入点必须分开**。

    以前按 asset_id 建表，同一素材复用两次、入点不同时后一条会把前一条盖掉
    （早段从后段的入点开播）。带上入点之后，一个入点一条素材、一条输入。
    """
    return f"{asset_id}@{int(start_frame)}"


@dataclass(frozen=True)
class Material:
    """一段空镜素材。尺寸和帧数都由探测得来，不是猜的。

    `id` 是施工单键（见 `material_key`），不是素材库的 asset_id ——
    同一个文件不同入点各占一条。
    """

    id: str
    source_index: int
    available_frames: int
    width: int
    height: int
    start_frame: int = 0
    #: 素材自己的帧率。跟成片帧率不一样时，要先转帧率再按成片帧数裁，
    #: 否则"素材 30fps、成片 25fps"会按素材帧数裁短、尾帧冻住（用户报的跳帧）。
    #: 探测给的是字符串（29.97 是 "30000/1001"），转换层用 parse_fps 转分数再取 float。
    fps: float = 0.0

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)


@dataclass(frozen=True)
class BrollSpec:
    """一段要被覆盖的区间。半开区间 [start_frame, end_frame)。"""

    id: str
    material_id: str
    start_frame: int
    end_frame: int
    fit_mode: str = COVER_CROP
    background: str = "black"

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class OverlaySpec:
    """一张要叠到成片上的透明 PNG（示例品牌 LOGO / 腾讯·字节警示语）。

    它只挂在**被空镜替换的区间**上：原片那些区间里的角标被新素材盖掉了，
    要按原位置补回来；没换的地方原片自己还有，不能重复叠。
    文件路径不进施工单，由调用方按 id 放进路径表（和 Material 一样），
    domain 不该知道文件存在哪。
    """

    id: str
    source_index: int


@dataclass(frozen=True)
class BgmSpec:
    id: str
    source_index: int
    start_frame: int
    end_frame: int
    gain_db: float = -18.0
    fade_in_frames: int = 0
    fade_out_frames: int = 0
    ducking: bool = False
    duck_threshold: float = 0.05
    duck_ratio: float = 8.0
    duck_attack_ms: int = 20
    duck_release_ms: int = 320
    #: 段渲染时 BGM 从素材中间开始：源文件偏移（帧）
    trim_start_frame: int = 0


@dataclass(frozen=True)
class BaseSpec:
    """源视频（口播原片）。它决定总时长和音轨。

    start_frame 是"成片第 0 帧对应源文件里的第几帧"，**单位是工程帧**；
    源片自己的帧率在 `source_fps` 里 —— 工程 fps 和源片 fps 解耦以后，
    graph 用 `start_frame/plan.fps*source_fps` 换成源帧再去 trim。
    旧工程/构造点不传 `source_fps`（0）= 和工程帧率一样，行为不变。
    has_audio 决定渲染时要不要处理音轨 —— 无声源片也要能跑。
    """

    source_index: int
    width: int
    height: int
    frame_count: int          # 成片的帧数（工程帧，已减去 start_frame）
    start_frame: int = 0      # 成片起点在源文件里的位置（工程帧）
    has_audio: bool = True
    loudness_target: float = -14.0
    loudness_peak: float = -1.5
    #: 源片帧率；0 = 和 plan.fps 相同（旧工程）。只在换算 trim 帧号时用。
    source_fps: float = 0.0
    #: 剪辑片段表（成片帧号 + 源片位置）。空 = 没切点，走老路径；有切点才 trim+concat。
    #: 源片位置是工程帧口径，和 start_frame 一样，换算成源帧在 fast_seek 里。
    clips: tuple[Clip, ...] = ()


@dataclass(frozen=True)
class AssSpec:
    """字幕文件。

    滤镜参数里不能直接写 Windows 绝对路径 —— 盘符的冒号会被当参数分隔符。
    所以拆成两半：filename 给滤镜用（纯文件名），directory 交给工作目录。
    见 docs/ENV_VERIFIED.md 3.8。

    fontsdir 同理，只能是**相对工作目录的目录名**（比如 "fonts"），
    不能是绝对路径。字体由 `infra/render/fonts.py` 提前拷进工作目录。
    """

    filename: str
    directory: str = ""
    fontsdir: str = ""

    @classmethod
    def of(cls, path, fontsdir: str = "") -> "AssSpec":
        target = Path(path)
        return cls(filename=target.name, directory=str(target.parent),
                   fontsdir=fontsdir)


@dataclass
class RenderPlan:
    canvas: Canvas
    fps: Fraction
    base: BaseSpec
    #: 键是 `material_key(asset_id, src_in_frame)`：同一素材不同入点各一条，
    #: 否则入点会互相覆盖（见 material_key 的说明）。BrollSpec.material_id 用同一个键。
    materials: dict[str, Material] = field(default_factory=dict)
    brolls: list[BrollSpec] = field(default_factory=list)
    bgms: list[BgmSpec] = field(default_factory=list)
    subtitles: AssSpec | None = None
    #: 角标/警示语。空表示这次导出不加（老接口不带参数时的行为，不能变）。
    overlays: list[OverlaySpec] = field(default_factory=list)
    #: 金粉/冰雪这类剪映粒子序列贴图（本机素材；缺失时渲染层退回纯 ASS）
    texture_overlays: list[TextureOverlaySpec] = field(default_factory=list)
    #: 花字（立体字幕）行的 PNG，整画布，按帧区间叠上去
    huazi_overlays: list[HuaziOverlaySpec] = field(default_factory=list)
    #: 带动画的花字行：入场动画段的烘焙帧序列（静止段仍走 huazi_overlays）
    huazi_frames: list[HuaziFrameOverlay] = field(default_factory=list)
    #: 整行特效行（金粉/冰雪）：这些行不写 ASS，整行由烘焙层负责
    row_effects: list[RowEffectSpec] = field(default_factory=list)
    #: 整行特效的动画段：mov 播完用 `eof_action=repeat` 停在最后一帧
    row_effect_frames: list[RowEffectFrameOverlay] = field(default_factory=list)

    def material_of(self, broll: BrollSpec) -> Material:
        material = self.materials.get(broll.material_id)
        if material is None:
            raise KeyError(f"空镜 {broll.id} 引用的素材 {broll.material_id} 不在计划里")
        return material

    def sorted_brolls(self) -> list[BrollSpec]:
        return sorted(self.brolls, key=lambda b: b.start_frame)

    def workdir(self) -> str | None:
        """跑 ffmpeg 时的工作目录。字幕文件按它解析。"""
        if self.subtitles and self.subtitles.directory:
            return self.subtitles.directory
        return None


# ---------- 几何计算：纯函数，不碰 ffmpeg ----------

def fit_within(source: tuple[int, int], target: tuple[int, int]) -> tuple[int, int]:
    """等比缩放到能完整放进目标框里的最大尺寸。"""
    src_w, src_h = source
    tar_w, tar_h = target
    scale = min(tar_w / src_w, tar_h / src_h)
    return (max(2, round(src_w * scale) // 2 * 2),
            max(2, round(src_h * scale) // 2 * 2))


def fill_target(source: tuple[int, int], target: tuple[int, int]) -> tuple[int, int]:
    """等比缩放到能盖满目标框的最小尺寸（会超出，配合裁切用）。"""
    src_w, src_h = source
    tar_w, tar_h = target
    scale = max(tar_w / src_w, tar_h / src_h)
    return (max(2, -(-round(src_w * scale) // 2) * 2),
            max(2, -(-round(src_h * scale) // 2) * 2))


def crop_offset(scaled: tuple[int, int], target: tuple[int, int]) -> tuple[int, int]:
    """居中裁切时的偏移量。"""
    return ((scaled[0] - target[0]) // 2, (scaled[1] - target[1]) // 2)


def pad_offset(fitted: tuple[int, int], target: tuple[int, int]) -> tuple[int, int]:
    """居中补边时的偏移量。"""
    return ((target[0] - fitted[0]) // 2, (target[1] - fitted[1]) // 2)


def loop_times(needed_frames: int, available_frames: int) -> int:
    """要循环几次才够。返回 0 表示不用循环。"""
    if available_frames <= 0:
        raise ValueError("素材可用帧数是 0，没法用")
    if needed_frames <= available_frames:
        return 0
    return -(-needed_frames // available_frames) - 1


def seconds(frame: int, fps: Fraction) -> str:
    """帧号 → 秒的字符串。滤镜里只能写秒，所以这里是唯一出口。"""
    value = frame_to_sec(frame, fps)
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"
