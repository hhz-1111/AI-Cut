"""配置里的默认值：路径、角标清单、检测阈值这些"不会变的东西"。

单独一块是因为 `config.py` 本体要管读文件、环境变量、各种解析，
再加这些常量就贴着 300 行红线了（AGENTS.md §2.2）。
"""

from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = Path("config") / "app.json"

# 项目目录：哪个老师、哪些关键词、专属空镜分类。配镜先认项目，再从这个项目的库里挑。
DEFAULT_PROJECTS_FILE = Path("config") / "projects.json"

#: 内置分类的"出厂版本"。升级安装不会覆盖用户的 projects.json（怕冲掉自加分类），
#: 所以新版加字段（比如子分类 children）时，靠它和用户配置里的 version 比对，
#: 启动时做一次性合并。由打包脚本从仓库的 config/projects.json 生成。
DEFAULT_PROJECTS_DEFAULTS_FILE = Path("config") / "projects.defaults.json"

DEFAULT_WORKSPACE = Path("workspace")

# 字幕字体。剪映"特黑体"的真身是思源黑体 Heavy（Apache 2.0），随仓库分发。
DEFAULT_FONTS_DIR = Path("assets") / "fonts"

# 字幕样式模板（字号/位置/颜色/描边）。文件不存在就用实测出来的默认值。
DEFAULT_STYLE_FILE = Path("config") / "style.json"

# 字幕入场动画预设表。文件不存在 = 不加动画（老行为），不是错误。
DEFAULT_TEXT_ANIMATIONS_FILE = Path("config") / "text_animations.json"

# 花字样式表。文件不存在 = 不加花字（老行为），不是错误。
DEFAULT_HUAZI_STYLES_FILE = Path("config") / "huazi_styles.json"

#: 整行特效参数表（金粉飘落 / 冰雪飘动）；不存在 = 不做整行特效，退回旧的 ASS 近似
DEFAULT_TEXT_EFFECTS_FILE = Path("config") / "text_effects.json"

# 整行特效的序列帧素材包（仓库自带，换机器不用装剪映、不用重跑导入）。
# 某个包缺了运行时还会退回本机导入目录（workspace/assets/jianying_textures）。
DEFAULT_EFFECT_ASSETS_DIR = Path("assets") / "anim_effects"

#: 安装包内置的空镜预设素材（只读）。启动时按内容哈希播种进用户素材库，见 infra/library_presets.py。
DEFAULT_PRESETS_DIR = Path("presets")

#: 安装包内置的数字人形象封面（只读）。启动时合并进 workspace/digital_human，见 infra/digital_human/cover_presets.py。
DEFAULT_DIGITAL_HUMAN_COVERS_DIR = Path("assets") / "digital_human_covers"

# 成片角标/警示语。三张图都是 1080×1920 整画布透明底，位置已经排好，
# 叠加时整张缩放上去即可。box 是"内容在画面里的占比"，只给字幕重叠预检用；
# 换图之后 box 会过期，要重新量（见 assets/overlays/README.md）。
DEFAULT_OVERLAY_DIR = Path("assets") / "overlays"
DEFAULT_WARNING = "tencent"


@dataclass(frozen=True)
class OverlayAsset:
    """一张要叠到成片上的透明 PNG。"""

    key: str
    label: str
    path: Path | None
    #: 内容包围盒（x0, y0, x1, y1），按画面宽高归一化到 0~1
    box: tuple[float, float, float, float]
    #: 导出界面里默认是不是勾上（警示语靠 default_warning 决定，不看这个）
    default_on: bool = False


DEFAULT_OVERLAYS = (
    OverlayAsset("logo", "示例品牌 LOGO", None, (0.0444, 0.0354, 0.3231, 0.1182), True),
    OverlayAsset("logo_banner_red", "示例品牌横幅（红底）", None,
                 (0.0630, 0.7292, 0.4296, 0.7573)),
    OverlayAsset("logo_banner_white", "示例品牌横幅（白底）", None,
                 (0.0630, 0.7292, 0.4296, 0.7568)),
    OverlayAsset("warning_tencent", "腾讯警示语（右下角三行）", None,
                 (0.4009, 0.8610, 0.9491, 0.9443)),
    OverlayAsset("warning_bytedance", "字节警示语（下方单行）", None,
                 (0.3093, 0.8635, 0.6907, 0.8896)),
)

# 调多模态模型要用的 key。**只从环境变量读，绝不写进配置文件**
ENV_VISION_KEY = "MIMO_API_KEY"
# 数字人：飞影和 Fish 各自一把 key；界面里分开填，环境变量可覆盖。
ENV_HIFLY_KEY = "HIFLY_API_KEY"
ENV_FISH_KEY = "FISH_API_KEY"

# 空镜检测的默认阈值。config/app.json 的 detection 段覆盖这里的每一项；
# 这些数原来散落在 shots.py / brolls.py / detector.py 的常量里（用户抱怨"很僵硬"）。
# 键名和 domain.video.brolls.DetectionConfig 的字段一一对应。
DEFAULT_DETECTION = {
    "high": 0.65,                    # 连续分 >= 它 → 判成空镜（换）
    "low": 0.35,                     # 连续分 <= 它 → 判成口播（保留）
    "min_frames": 8,                 # 短于这个的空镜区间丢掉
    "head_frames": 0,                # 片头保护帧数；0 = 从第 0 帧开始检测
    "max_broll_sec": 4.0,            # 长空镜内部二次细切的最长时长
    "short_broll_sec": 1.2,          # 短于这个的空镜并入邻段；并不了就丢掉
    "short_broll_gap_sec": 0.5,      # 只在短空镜与邻段之间空隙不超过它时合并
    "max_shots": 200,                # 一条片最多分析多少个镜头
    "cut_threshold": 32.0,           # 粗切阈值（PySceneDetect ContentDetector）
    "min_shot_frames": 15,           # 粗切最短镜头帧数
    "fine_threshold": 5.0,           # 长空镜内部细切的低阈值
    "fine_min_shot_frames": 8,       # 细切最短段帧数
    "boundary_radius_frames": 3,     # 边界复核往两边各看几帧
    "boundary_min_peak": 18.0,       # 边界复核的灰差峰门槛（0~255）
}

#: detection 段允许出现的键（写错一个就报错，别悄悄忽略）。
DETECTION_KEYS = frozenset(DEFAULT_DETECTION)

#: 这几个键必须是整数（帧数/个数）；JSON 里写成 3.0 也收，但落成 int。
DETECTION_INT_KEYS = frozenset({
    "min_frames", "head_frames", "max_shots", "min_shot_frames",
    "fine_min_shot_frames", "boundary_radius_frames",
})

# 配镜检索口径（app.json 的 match 段）。3.4 之前的规则是"原片大类硬边界"，
# 现在默认 soft：意图定类 + 画面描述排序；出问题把它改回 hard 就回到旧行为。
DEFAULT_MATCH = {
    "scope_mode": "soft",
}

#: match 段允许出现的键（写错一个就报错，别悄悄忽略）。
MATCH_KEYS = frozenset(DEFAULT_MATCH)

#: 口径只认这两个值（和 `domain.video.retrieval.SCOPE_MODES` 同一套，单测钉住）。
MATCH_SCOPE_MODES = ("soft", "hard")

#: 环境变量临时覆盖 app.json 的 match.scope_mode —— 出问题不进配置文件也能一键回 hard。
ENV_MATCH_SCOPE_MODE = "CUT_MATCH_SCOPE_MODE"


def match_section(values: dict | None = None, env=None) -> dict:
    """app.json 的 match 段 + 环境变量 → 规范化后的 dict（写坏的键报错，写坏的值回默认）。

    为什么非法值回 soft 而不是报错：配镜口径是"可逆开关"，配置写坏了不该让整个应用起不来；
    但 key 写错要报错（那是编辑错误，静默忽略会让人以为改生效了）。
    """
    merged = dict(DEFAULT_MATCH)
    rows = dict(values or {})
    unknown = sorted(set(rows) - MATCH_KEYS)
    if unknown:
        raise ValueError(f"config/app.json 的 match 段有未知键：{'、'.join(unknown)}")
    mode = str((env or {}).get(ENV_MATCH_SCOPE_MODE) or rows.get("scope_mode")
               or DEFAULT_MATCH["scope_mode"])
    merged["scope_mode"] = mode if mode in MATCH_SCOPE_MODES else DEFAULT_MATCH["scope_mode"]
    return merged


def prefilter_config_of(values: dict | None = None):
    """app.json 的 match 段 → `domain.video.retrieval.PrefilterConfig`。

    为什么放在 infra：阈值/开关属于"运行配置"，domain 只接受一份 PrefilterConfig，
    不自己读 config 文件（依赖方向 api → domain → infra）。
    目前只外置 scope_mode；权重留在 PrefilterConfig 的默认值里，调参时按需注入。
    """
    from ..domain.video.retrieval import PrefilterConfig

    mode = match_section(values)["scope_mode"]
    return PrefilterConfig(scope_mode=mode)
