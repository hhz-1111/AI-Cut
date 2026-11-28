"""运行配置：工程存哪、素材库在哪、成片放哪、检测要用的东西在哪。

规矩是"硬编码阈值/路径一律外置"（AGENTS.md §2.2），所以这些都不许写死在代码里。
两级来源，后者覆盖前者：
  1. `config/app.json`（可以没有，那就全用默认值）
  2. 环境变量（CUT_PROJECTS_DIR / CUT_LIBRARY_DIR / CUT_OUTPUT_DIR / MIMO_API_KEY /
     CUT_PREVIEW_QUERY_CACHE=0/false/off 关预览查询缓存（默认开，见 preview_effect_cache）/
     CUT_MATCH_SCOPE_MODE=soft/hard 临时覆盖配镜口径（app.json 的 match.scope_mode）/
     CUT_GPU_GOLD_BATCH=0/false/off 关 gold 整段 GPU 批处理，默认开）

⚠️ **API key 只从环境变量读，配置文件里不放** —— 配置文件容易被误提交。

为什么用 JSON 不用 YAML：读 YAML 要再装一个库，而这里只有几个路径，
JSON 是标准库自带的，少一个依赖少一份将来要维护的东西。

注意 app.json 不进版本库（.gitignore 里有），另给一份 config.example.json 做样板。
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from ..domain.video.project import ProjectCatalog
from ..domain.limits import BROLL_MAX_SEC
from .config_defaults import (
    CONFIG_FILE,
    DEFAULT_DETECTION,
    DEFAULT_EFFECT_ASSETS_DIR,
    DEFAULT_MATCH,
    DEFAULT_DIGITAL_HUMAN_COVERS_DIR,
    DEFAULT_FONTS_DIR,
    DEFAULT_HUAZI_STYLES_FILE,
    DEFAULT_TEXT_EFFECTS_FILE,
    DEFAULT_OVERLAYS,
    DEFAULT_OVERLAY_DIR,
    DEFAULT_PROJECTS_FILE,
    DEFAULT_PRESETS_DIR,
    DEFAULT_PROJECTS_DEFAULTS_FILE,
    DEFAULT_STYLE_FILE,
    DEFAULT_TEXT_ANIMATIONS_FILE,
    DEFAULT_WARNING,
    DEFAULT_WORKSPACE,
    DETECTION_INT_KEYS,
    DETECTION_KEYS,
    ENV_FISH_KEY,
    ENV_HIFLY_KEY,
    ENV_VISION_KEY,
    match_section,
    OverlayAsset,
)
from .project.catalog_migrate import merge_catalog_defaults
from .settings import stored_key


@dataclass(frozen=True)
class AppConfig:
    """三个目录 + 检测和字幕要用的东西。

    路径都是绝对路径 —— 相对路径会因为启动目录不同而指到别处。
    """

    projects_dir: Path
    library_dir: Path
    output_dir: Path
    fonts_dir: Path | None = None
    style_file: Path | None = None
    #: 字幕入场动画预设表；文件不存在 = 不加动画
    text_animations_file: Path | None = None
    #: 花字样式表；文件不存在 = 不加花字
    huazi_styles_file: Path | None = None
    #: 剪映粒子序列贴图目录（本机自用素材，不进仓库）；不存在 = 退回纯 ASS 近似
    #: 整行特效参数表（金粉飘落 / 冰雪飘动）；文件不存在 = 不做整行特效
    text_effects_file: Path | None = None
    texture_root: Path | None = None
    #: 仓库自带的序列帧素材包目录（换机器不用重跑剪映导入）；缺包时退回 texture_root
    effect_assets_dir: Path | None = None
    #: 安装包内置的空镜预设（只读；启动时按内容哈希播种进用户素材库）
    presets_dir: Path | None = None
    #: 安装包内置的数字人形象封面（只读；启动时合并进 workspace/digital_human）
    digital_human_covers_dir: Path | None = None
    vision_api_key: str = ""
    hifly_api_key: str = ""
    fish_api_key: str = ""
    projects: ProjectCatalog = ProjectCatalog()
    #: 项目目录文件本身（配镜计划缓存要按它的内容失效）
    projects_file: Path | None = None
    #: 成片角标/警示语：导出界面读它，渲染按开关选用哪几张。
    export_overlays: tuple[OverlayAsset, ...] = DEFAULT_OVERLAYS
    export_default_warning: str = DEFAULT_WARNING
    #: 自动配镜的空镜段最短/最长（秒）：太短一闪而过，太长观众会走神。
    broll_min_sec: float = 1.2
    broll_max_sec: float = BROLL_MAX_SEC
    #: 分段规则（mode/target_lines/...）。空字典 = 代码默认（shot，老行为）。
    #: 见 `domain/video/beats.SegmentConfig`。
    segment: dict = field(default_factory=dict)
    #: 空镜检测的阈值（app.json 的 detection 段，已和 DEFAULT_DETECTION 合并）。
    #: 键跟 `domain/video/brolls.DetectionConfig` 一一对应，装配时整段传进去。
    detection: dict = field(default_factory=lambda: dict(DEFAULT_DETECTION))
    #: 配镜检索口径（app.json 的 match 段）：scope_mode = soft（默认，3.4 新口径）/
    #: hard（回到 2026-11-08 的原片大类硬边界，出问题一键回滚）。
    match: dict = field(default_factory=lambda: dict(DEFAULT_MATCH))
    #: 自动量测字幕样式的阈值（纯色判定、置信度门槛等）。空字典 = 用代码里的默认值。
    style_probe: dict = field(default_factory=dict)
    #: work/seg_* 片段缓存的总上限（MB）；超过就按最久没用的删。
    segment_cache_max_mb: int = 2048
    #: gold 整段 GPU 批处理开关（CUT_GPU_GOLD_BATCH=0/false/off 显式关，默认开）。
    #: 开 = gold 行先试 batch；一帧不产直接回 CPU（不回退到逐帧 gold GPU）。
    #: 默认开的依据见 docs/GPU_GOLD_BATCH.md：单行 17.83s vs CPU 32.78s，质量过 H7。
    gpu_gold_batch: bool = True
    #: 跨源隔离响应头开关（CUT_COOP_COEP=1/true/on 开，默认关）。
    #: 开了 JASSUB 才能用 SharedArrayBuffer 多线程；但 COEP 会拦跨源资源，先灰度。
    #: 只在 create_web_app 生效，create_app 的调用方（测试/内部脚本）不受影响。
    coop_coep: bool = False
    #: 预览整行特效查询缓存开关（CUT_PREVIEW_QUERY_CACHE=0/false/off 关，默认开）。
    #: 开 = `effects_of` 的逐行查询结果进程内缓存（LRU+TTL），预览 12ms→3~5ms；
    #: 只缓存"就绪"结果，行内容/样式/画质/gl 变化都 miss；失败自动降级不缓存。
    preview_query_cache: bool = True

    @classmethod
    def load(cls, root=None, env=None) -> "AppConfig":
        """从配置文件 + 环境变量读配置。两者都没有就用默认值。"""
        root = Path(root or Path.cwd()).resolve()
        env = os.environ if env is None else env
        values = _from_file(root / CONFIG_FILE)

        workspace = root / DEFAULT_WORKSPACE
        projects_file = _resolve(root, values.get("projects_file"),
                                 root / DEFAULT_PROJECTS_FILE)
        # 升级安装不覆盖用户的 projects.json；新版加的分类字段（子分类）在这里补一次
        defaults_file = _resolve(
            root, values.get("projects_defaults_file"),
            root / DEFAULT_PROJECTS_DEFAULTS_FILE)
        merge_catalog_defaults(projects_file, defaults_file)
        return cls(
            projects_dir=_resolve(root, env.get("CUT_PROJECTS_DIR")
                                  or values.get("projects_dir"), workspace / "projects"),
            library_dir=_resolve(root, env.get("CUT_LIBRARY_DIR")
                                 or values.get("library_dir"), workspace / "library"),
            output_dir=_resolve(root, env.get("CUT_OUTPUT_DIR")
                                or values.get("output_dir"), workspace / "output"),
            fonts_dir=_resolve(root, env.get("CUT_FONTS_DIR")
                               or values.get("fonts_dir"), root / DEFAULT_FONTS_DIR),
            style_file=_resolve(root, env.get("CUT_STYLE_FILE")
                                or values.get("style_file"), root / DEFAULT_STYLE_FILE),
            text_animations_file=_resolve(
                root, env.get("CUT_TEXT_ANIMATIONS_FILE")
                or values.get("text_animations_file"),
                root / DEFAULT_TEXT_ANIMATIONS_FILE),
            huazi_styles_file=_resolve(
                root, env.get("CUT_HUAZI_STYLES_FILE")
                or values.get("huazi_styles_file"),
                root / DEFAULT_HUAZI_STYLES_FILE),
            text_effects_file=_resolve(
                root, env.get("CUT_TEXT_EFFECTS_FILE")
                or values.get("text_effects_file"),
                root / DEFAULT_TEXT_EFFECTS_FILE),
            texture_root=_resolve(
                root, env.get("CUT_TEXTURE_ROOT") or values.get("texture_root"),
                workspace / "assets" / "jianying_textures"),
            effect_assets_dir=_resolve(
                root, env.get("CUT_EFFECT_ASSETS_DIR")
                or values.get("effect_assets_dir"),
                root / DEFAULT_EFFECT_ASSETS_DIR),
            presets_dir=_resolve(
                root, env.get("CUT_PRESETS_DIR") or values.get("presets_dir"),
                root / DEFAULT_PRESETS_DIR),
            digital_human_covers_dir=_resolve(
                root, env.get("CUT_DIGITAL_HUMAN_COVERS_DIR")
                or values.get("digital_human_covers_dir"),
                root / DEFAULT_DIGITAL_HUMAN_COVERS_DIR),
            vision_api_key=_api_key(env, ENV_VISION_KEY) or stored_key(workspace),
            hifly_api_key=_api_key(env, ENV_HIFLY_KEY)
            or stored_key(workspace, "hifly_api_key"),
            fish_api_key=_api_key(env, ENV_FISH_KEY)
            or stored_key(workspace, "fish_api_key"),
            projects=_load_catalog(projects_file),
            projects_file=projects_file,
            export_overlays=_export_overlays(root, values.get("export")),
            export_default_warning=_default_warning(values.get("export")),
            broll_min_sec=_seconds(values.get("broll_min_sec"), 1.2, "broll_min_sec"),
            broll_max_sec=_seconds(values.get("broll_max_sec"), BROLL_MAX_SEC, "broll_max_sec"),
            segment_cache_max_mb=_positive_int(
                values.get("segment_cache_max_mb"), 2048, "segment_cache_max_mb"),
            segment=_section(values.get("segment"), "segment"),
            detection=_detection(values.get("detection"), DEFAULT_DETECTION),
            match=match_section(values.get("match"), env),
            style_probe=dict(values.get("style_probe") or {}),
            gpu_gold_batch=_flag(env.get("CUT_GPU_GOLD_BATCH"), default=True),
            coop_coep=_flag(env.get("CUT_COOP_COEP"), default=False),
            preview_query_cache=_flag(env.get("CUT_PREVIEW_QUERY_CACHE"),
                                      default=True),
        )

    def has_vision_key(self) -> bool:
        """有没有配多模态的 key。没有的话检测跑不了，得明确告诉用户。"""
        return bool(self.vision_api_key)

    def has_hifly_key(self) -> bool:
        return bool(self.hifly_api_key)

    def has_fish_key(self) -> bool:
        return bool(self.fish_api_key)

    @property
    def workspace_dir(self) -> Path:
        """工作目录：素材库的上一级。缓存、缩略图、回收站都放这里。"""
        return self.library_dir.parent

    @property
    def huazi_cache_dir(self) -> Path:
        """花字 PNG 缓存：预览和出片共用同一张图（key 相同就不会重复画）。"""
        return self.workspace_dir / "cache" / "huazi"

    @property
    def effect_cache_dir(self) -> Path:
        """整行特效的烘焙缓存：一行一个目录（帧序列 + 定格图 + mov）。"""
        return self.workspace_dir / "cache" / "effect"

    def ensure_dirs(self) -> None:
        """三个目录都建出来。启动时建一次，省得后面每处都要判断。"""
        for folder in (self.projects_dir, self.library_dir, self.output_dir):
            folder.mkdir(parents=True, exist_ok=True)


def _api_key(env, name: str) -> str:
    """API key：优先进程环境变量；Windows 上兜底读用户级环境变量。

    为什么兜底：用户在 Windows 里用 setx 配了 key，但已经开着的程序
    （资源管理器、启动.bat、编辑器终端）拿到的还是登录时的旧环境。
    这里从注册表的 HKCU\\Environment 读同一份值，重启服务就能用，不用注销。
    **只读环境变量，不碰任何配置文件**。
    """
    key = str(env.get(name, "")).strip()
    if key or os.name != "nt" or env is not os.environ:
        return key
    return _windows_user_env(name)


def _section(value, label: str) -> dict:
    """配置里的一个对象块。写错了报清楚是哪个字段，别悄悄用默认值。"""
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} 要是一个对象（花括号），收到 {value!r}")
    return dict(value)


def _detection(value, fallback: dict) -> dict:
    """detection 段：合并默认值，只认已知字段，值必须是数字。

    阈值写错（拼错键名、把 0.65 写成字符串）如果悄悄用默认值，用户会以为改了
    没生效；所以这里当场报清楚是哪个字段。
    """
    merged = {**fallback, **_section(value, "detection")}
    unknown = sorted(set(merged) - DETECTION_KEYS)
    if unknown:
        raise ValueError(f"detection 段有不认识的字段：{'、'.join(unknown)}")
    for key, item in merged.items():
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"detection.{key} 要写数字，收到 {item!r}")
        if key in DETECTION_INT_KEYS:
            merged[key] = int(item)
        else:
            merged[key] = float(item)
    return merged


def _seconds(value, fallback: float, label: str) -> float:
    """通用秒数配置。写错了报清楚是哪个字段。"""
    if value in (None, ""):
        return fallback
    try:
        seconds = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 要是秒数，收到 {value!r}") from exc
    if seconds <= 0:
        raise ValueError(f"{label} 要大于 0，收到 {value!r}")
    return seconds


def _flag(value, default: bool = False) -> bool:
    """环境变量开关：1/true/on 开；0/false/off 关；不写/写歪了用 default。"""
    text = str(value or "").strip().lower()
    if text in {"1", "true", "on"}:
        return True
    if text in {"0", "false", "off"}:
        return False
    return default


def _positive_int(value, fallback: int, label: str) -> int:
    """配置里的正整数（缓存上限之类）；写错要报字段名。"""
    if value in (None, ""):
        return fallback
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 要是正整数，收到 {value!r}") from exc
    if number <= 0:
        raise ValueError(f"{label} 要大于 0，收到 {value!r}")
    return number


def _windows_user_env(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as handle:
            value, _ = winreg.QueryValueEx(handle, name)
            return str(value).strip()
    except (ImportError, OSError):
        return ""


def _from_file(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"配置文件读不出来（{path}）：{exc}") from exc


def _resolve(root: Path, value, fallback: Path) -> Path:
    """相对路径按项目根算，别按当前目录 —— 不然从子目录启动就指错了。"""
    if not value:
        return fallback.resolve()
    candidate = Path(value)
    return (root / candidate).resolve() if not candidate.is_absolute() else candidate


def _default_warning(values) -> str:
    section = values if isinstance(values, dict) else {}
    warning = str(section.get("default_warning") or DEFAULT_WARNING)
    if warning not in ("tencent", "bytedance"):
        raise ValueError(
            f"export.default_warning 只能写 tencent 或 bytedance，收到 {warning!r}")
    return warning


def _export_overlays(root: Path, values) -> tuple[OverlayAsset, ...]:
    """三张角标图：默认用 assets/overlays 下的同名文件，app.json 可覆盖路径/包围盒/默认开关。"""
    section = values if isinstance(values, dict) else {}
    overrides = section.get("overlays") or {}
    assets: list[OverlayAsset] = []

    for default in DEFAULT_OVERLAYS:
        raw = overrides.get(default.key) or {}
        if isinstance(raw, str):
            raw = {"path": raw}
        fallback = root / DEFAULT_OVERLAY_DIR / f"{default.key}.png"
        assets.append(OverlayAsset(
            key=default.key,
            label=default.label,
            path=_resolve(root, raw.get("path"), fallback),
            box=_box(raw.get("box"), default.box),
            default_on=bool(raw.get("default_on", default.default_on)),
        ))
    return tuple(assets)


def _box(value, fallback):
    """包围盒是四个 0~1 的数；写错要当场报清楚，别默默用默认值。"""
    if value is None:
        return fallback
    try:
        numbers = tuple(float(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"角标包围盒要写成 [x0,y0,x1,y1] 四个数字，收到 {value!r}") from exc
    if len(numbers) != 4 or not all(0.0 <= number <= 1.0 for number in numbers):
        raise ValueError(
            f"角标包围盒要写成 [x0,y0,x1,y1] 且都在 0~1 之间，收到 {value!r}")
    return numbers


def _load_catalog(path: Path) -> ProjectCatalog:
    """读项目目录。没有这个文件不算错（老工程/测试不需要它），但写坏了要报清楚。"""
    if not path.is_file():
        return ProjectCatalog()
    try:
        return ProjectCatalog.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, KeyError, ValueError) as exc:
        raise ValueError(f"项目目录读不出来（{path}）：{exc}") from exc
