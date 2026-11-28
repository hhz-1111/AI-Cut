"""应用的装配：配置、仓库、渲染器、路由。

这里是**组合根**（composition root）：只有这一层知道"用哪个具体实现"。
domain 只认接口，infra 只提供实现，把它们接起来是这里的活。

所以 api 允许 import infra —— 那是装配，不是业务逻辑。
一旦在 routes 里看到 if/else 判断业务规则，那就是写错地方了，该往下推。
"""

from pathlib import Path
import os
from dataclasses import replace

from fastapi import FastAPI, HTTPException

from ..domain.project import ProjectRepository
from ..domain.subtitle import load_catalog, load_huazi_catalog, load_template
from ..domain.video.brolls import DetectionConfig
from ..infra.catalog_store import CatalogStore
from ..infra.config import AppConfig
from ..infra import llm_presets
from ..infra.jobs import JobManager
from ..infra.library_presets import start_seed
from ..infra.media import FFprobeMediaProbe, FileLibraryFactory
from ..infra.media_index import MediaIndex
from ..infra.material_meta import MaterialMeta
from ..infra.settings import LLM_PROVIDER_FIELD, LocalSettings
from ..infra.project import FileProjectRepository
from ..infra.project import manifest as draft_manifest
from ..infra.project.layout import migrate_layout
from ..infra.staging import StagingStore
from ..infra.render import (
    FFmpegRenderer,
    HuaziOverlayFactory,
    LocalFontProvider,
    build_graph,
)
from ..infra.render.huazi import HUAZI_REVISION
from ..infra.render.effect_assets import EffectAssets
from ..infra.render.effect_bake import EFFECT_REVISION, RowEffectBaker
from ..infra.render.effect_chars import EffectTextLayers
from ..infra.render.effect_cpu import CpuNumpyRenderer
from ..infra.render.effect_gpu_snow import GpuSnowRenderer
from ..infra.render.effect_gpu_gold import GpuGoldBatchRenderer
from ..infra.render.gpu_gold import AutoEffectRenderer, GpuGoldRenderer
from ..infra.render.effect_params import load_effect_catalog
from ..infra.render.effect_text import EffectTextRenderer
from ..infra.render.encoder import choose_encoder
from ..infra.render.huazi_bake import HuaziBaker
from ..infra.render.huazi_chars import HuaziCharFactory
from ..infra.trash import TrashStore
from ..infra.video import (
    MiMoShotClassifier,
    PySceneShotDetector,
    vision,
)
from ..infra.video.classify_cache import CachedShotClassifier
from . import (routes, routes_animations, routes_apply, routes_assets,
               routes_audio, routes_catalog, routes_clips, routes_effect_frames,
               routes_export, routes_export_job, routes_fonts, routes_huazi,
               routes_intervals, routes_library, routes_materials, routes_match,
               routes_media, routes_media_sprite, routes_plan, routes_render,
               routes_settings,
               routes_subtitles, routes_digital_human, routes_digital_human_breath,
               routes_digital_human_broll)
from .digital_human_breath_service import DigitalHumanBreathService
from .digital_human_broll_service import DigitalHumanBrollService
from .digital_human_service import DigitalHumanService
from ..infra.digital_human.cover_presets import merge_cover_presets
from .library_pages import collect_rows
from .material_profile import MaterialProfiler
from .schemas import API_TITLE, API_VERSION


def create_app(config: AppConfig | None = None,
               repository: ProjectRepository | None = None,
               encoder: str | None = None) -> FastAPI:
    """建应用。测试可以塞自己的配置、仓库、编码器进来。

    encoder 不传就自动挑（有能跑的 nvenc 就用，否则 libx264）—— 安装包给别人的
    机器不一定有显卡，不能让"点了导出"才失败。见 infra/render/encoder.py。
    """
    settings = config or AppConfig.load()
    settings.ensure_dirs()
    # 安装包带的数字人封面先合并（只补缺，不覆盖用户自己截的）
    merge_cover_presets(settings.digital_human_covers_dir,
                        settings.workspace_dir / "digital_human")
    # 老布局的历史/成片搬进各自草稿文件夹；没清单的老工程补一份（2026-11-07 方案 C）
    migrate_layout(settings.projects_dir, settings.output_dir)
    draft_manifest.ensure_all(settings.projects_dir)

    app = FastAPI(title=API_TITLE, version=API_VERSION)
    app.state.config = settings
    app.state.repository = repository or FileProjectRepository(settings.projects_dir)
    app.state.library_factory = FileLibraryFactory(settings.library_dir)
    app.state.probe = FFprobeMediaProbe()
    # 素材库页面用的缓存和元数据：88 条素材不能每次都重新 ffprobe + 哈希
    app.state.media_index = MediaIndex(settings.workspace_dir / "media_index.json")
    # 上传后读懂画面走后台：上传接口不能等模型（用户反馈上传像卡住）
    app.state.profiler = MaterialProfiler(lambda: app.state.config, app.state.media_index)
    app.state.material_meta = MaterialMeta(settings.workspace_dir / "materials_meta.json")
    app.state.trash = TrashStore(settings.workspace_dir / "trash", settings.library_dir)
    # 上传暂存区：AI 认完分类、人确认之前，文件先放这儿（不参与扫盘）
    app.state.staging = StagingStore(settings.workspace_dir / "staging")
    # 本机设置（AI key 界面配置）。环境变量优先，见 infra/config.py
    app.state.local_settings = LocalSettings(settings.workspace_dir / "settings.json")
    _migrate_legacy_provider(app.state.local_settings)
    # 升级兼容：老设置文件只有一把 vision key（历史语义是 MiMo 的），还没新字段时先拿它用
    app.state.llm_legacy_key = _legacy_vision_key(settings, app.state.local_settings)
    app.state.digital_human = DigitalHumanService(
        settings.workspace_dir / "digital_human", lambda: app.state.config)
    app.state.digital_human_breath = DigitalHumanBreathService(
        app.state.digital_human.root, app.state.digital_human.store)
    app.state.digital_human_broll = DigitalHumanBrollService(
        app.state.digital_human.root, app.state.digital_human.store,
        lambda: collect_rows(app.state), lambda: app.state.config,
        state_provider=lambda: app.state)
    # 新建分类要改 config/projects.json；写操作在这里串行化
    app.state.catalog = CatalogStore(settings.projects_file, settings.library_dir)
    app.state.renderer = FFmpegRenderer(encoder=encoder or choose_encoder())
    # 字幕字体：剪映"特黑体"的真身随仓库放在 assets/fonts，出片时拷进工作目录
    app.state.fonts = LocalFontProvider(settings.fonts_dir)
    # 字幕样式（字号/位置/颜色/描边）。配置文件没有就用实测出来的默认值。
    app.state.style_template = load_template(settings.style_file)
    # 字幕入场动画预设表。文件没有 = 空表 = 不加动画（老工程画面不能变）。
    app.state.animation_catalog = load_catalog(settings.text_animations_file)
    # 花字样式表 + 栅格器。样式表没有 = 空表 = 不加花字（老工程画面不能变）。
    app.state.huazi_catalog = load_huazi_catalog(settings.huazi_styles_file)
    app.state.huazi_factory = HuaziOverlayFactory(
        app.state.huazi_catalog,
        settings.fonts_dir or Path("assets") / "fonts",
        settings.huazi_cache_dir,
        texture_root=settings.texture_root)
    # 面板缩略图地址带上这个版本号，改了标定/算法后浏览器不会拿旧图
    app.state.huazi_revision = HUAZI_REVISION
    # 逐字栅格器：花字叠入场动画时按字画、按帧烘焙
    app.state.huazi_chars = HuaziCharFactory(app.state.huazi_factory)
    app.state.huazi_bake_factory = lambda fps: HuaziBaker(
        app.state.huazi_factory, app.state.huazi_chars, fps)
    # 剪映粒子序列贴图目录（本机导入；没有就退回纯 ASS 近似）
    app.state.texture_root = settings.texture_root

    # 整行特效（金粉/冰雪）：参数表 + 文字层栅格 + 烘焙器。缺参数表/缺依赖时
    # available()=False，字幕行照旧走 ASS 近似（不能让出片挂掉）。
    app.state.effect_catalog = load_effect_catalog(settings.text_effects_file)
    # 序列帧优先读仓库自带素材包（换机器不用装剪映），缺了再退回本机导入目录
    app.state.effect_assets = EffectAssets(settings.texture_root,
                                           settings.effect_assets_dir)
    app.state.effect_text = EffectTextRenderer(settings.fonts_dir)
    text_layers = EffectTextLayers(app.state.effect_text, app.state.huazi_factory)
    renderer = None
    gpu_effects = os.environ.get("CUT_GPU_EFFECTS", "").lower() in {"1", "true", "on"}
    # gold 整段批处理开关独立于 CUT_GPU_EFFECTS（默认开，CUT_GPU_GOLD_BATCH=0 关）：
    # 不能和 CUT_GPU_EFFECTS 合并 —— 那会把仍比 CPU 慢的 snow GPU 一起打开。
    # 默认开时只构造 gold 批处理，snow 逐帧 GPU 仍然关着（上面那两个参数都是 None）。
    if gpu_effects or settings.gpu_gold_batch:
        renderer = AutoEffectRenderer(
            CpuNumpyRenderer(text_layers, app.state.effect_assets),
            GpuSnowRenderer(text_layers, app.state.effect_assets) if gpu_effects else None,
            GpuGoldRenderer(text_layers, app.state.effect_assets) if gpu_effects else None,
            gpu_gold_batch=(GpuGoldBatchRenderer(text_layers, app.state.effect_assets)
                            if settings.gpu_gold_batch else None),
        )
    app.state.effect_baker = RowEffectBaker(
        app.state.effect_catalog,
        text_layers,
        app.state.effect_assets,
        settings.effect_cache_dir,
        renderer=renderer,
    )
    app.state.effect_revision = EFFECT_REVISION
    # 拼滤镜图的函数也挂在状态上：出片流程要用，但 domain 不许 import infra
    app.state.build_graph = build_graph
    # 后台任务：配镜要几分钟，同步请求会挂死。单工作线程，避免多个重活互相拖慢。
    app.state.jobs = JobManager(max_workers=1)
    # 检测结果在进程内 + 落盘复用：同一条片子再跑 /match 不重新切镜头
    app.state.detection_cache = {}
    # 模型服务：装配当前 provider + 它的 key，然后装检测（缺 key 就装空实现）
    apply_llm_settings(app)
    _include_routers(app)
    # 安装包带的空镜预设后台播种：首次要拷 1GB+，不能挡着界面启动
    start_seed(settings)
    return app


def _include_routers(app: FastAPI) -> None:
    """挂全部路由。单独抽出来只是为了让 create_app 短到一眼看完。"""
    app.include_router(routes.router, prefix="/api")
    app.include_router(routes_render.router, prefix="/api")
    app.include_router(routes_export_job.router, prefix="/api")
    app.include_router(routes_export.router, prefix="/api")
    app.include_router(routes_assets.router, prefix="/api")
    app.include_router(routes_match.router, prefix="/api")
    app.include_router(routes_plan.router, prefix="/api")
    app.include_router(routes_apply.router, prefix="/api")
    app.include_router(routes_intervals.router, prefix="/api")
    app.include_router(routes_clips.router, prefix="/api")
    app.include_router(routes_library.router, prefix="/api")
    app.include_router(routes_materials.router, prefix="/api")
    app.include_router(routes_media.router, prefix="/api")
    app.include_router(routes_media_sprite.router, prefix="/api")
    app.include_router(routes_audio.router, prefix="/api")
    app.include_router(routes_catalog.router, prefix="/api")
    app.include_router(routes_settings.router, prefix="/api")
    app.include_router(routes_digital_human.router, prefix="/api")
    app.include_router(routes_digital_human_breath.router, prefix="/api")
    app.include_router(routes_digital_human_broll.router, prefix="/api")
    app.include_router(routes_fonts.router, prefix="/api")
    app.include_router(routes_animations.router, prefix="/api")
    app.include_router(routes_huazi.router, prefix="/api")
    app.include_router(routes_effect_frames.router, prefix="/api")
    app.include_router(routes_subtitles.router, prefix="/api")
    _reject_unknown_api(app)


def _reject_unknown_api(app: FastAPI) -> None:
    """不存在的 /api 路径统一回 404。

    挂前端静态目录后，未匹配的 POST 会被 StaticFiles 接住回 405 —— 对"接口已经下掉"
    这件事来说 405 会让人误以为路径还在、只是方法不对。这里明确兜底成 404。
    """

    @app.api_route("/api/{path:path}",
                   methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def _api_not_found(path: str) -> None:
        raise HTTPException(status_code=404, detail=f"接口不存在：/api/{path}")


def apply_llm_settings(app: FastAPI) -> str:
    """按本机设置 + 环境变量切模型服务，并重建检测。

    启动和设置页保存后都调这里（必须幂等）：切换后所有走多模态的调用立刻换到新
    provider；`state.config.vision_api_key` 也同步成当前 provider 的 key，这样
    已有调用方（matching_pipeline 等）拿到的就是对的 key，不用一处处改。
    """
    state = app.state
    provider = state.local_settings.llm_provider()
    preset = llm_presets.preset_of(provider)
    env_keys = llm_presets.env_keys(preset)
    if not env_keys and llm_presets.env_key(preset):
        env_keys = [llm_presets.env_key(preset)]
    stored_keys = state.local_settings.llm_keys(provider)
    if not stored_keys and state.llm_legacy_key:
        stored_keys = [state.llm_legacy_key]
    keys = env_keys or stored_keys
    vision.configure_provider(provider, keys[0] if keys else "", keys=keys)
    state.config = replace(state.config, vision_api_key=vision.current_api_key())
    attach_detection(app, state.config)
    return provider


def _migrate_legacy_provider(local_settings) -> None:
    """升级迁移：没存过 provider/新 key、只设了 MIMO_API_KEY 的老环境继续按 MiMo 跑。

    老文档让用户把 MiMo key 放环境变量里；升级后直接按新默认切 qwen 会一把 key
    都没有（qwen 也不能拿 MiMo 的 key 去打自己的网关）。用户显式选过 provider
    或存过新 key 就不再猜。
    """
    data = local_settings.load()
    if LLM_PROVIDER_FIELD in data or any(
            str(data.get(name) or "").strip() for name in llm_presets.KEY_FIELDS):
        return
    if (not os.environ.get("LLM_API_KEY", "").strip()
            and os.environ.get("MIMO_API_KEY", "").strip()):
        local_settings.set_llm_provider("mimo")


def _legacy_vision_key(settings: AppConfig, local_settings) -> str:
    """升级兼容：老设置文件只有一把 vision key（那是 MiMo 的），没新字段时先用它。"""
    data = local_settings.load()
    if any(str(data.get(name) or "").strip() for name in llm_presets.KEY_FIELDS):
        return ""
    return str(getattr(settings, "vision_api_key", "") or "").strip()


def attach_detection(app: FastAPI, settings: AppConfig) -> None:
    """把检测要用的东西装上。缺 key 时不装 —— 接口会给明确提示。

    设置页保存 key 后会再调一次（热生效），所以这里必须是幂等的。
    切镜头阈值走 `config/app.json` 的 `detection` 段；没配就用代码默认值。
    """
    detection = getattr(settings, "detection", None) or {}
    defaults = DetectionConfig()
    app.state.detect_shots = PySceneShotDetector(
        threshold=float(detection.get("cut_threshold", defaults.cut_threshold)),
        min_frames=int(detection.get("min_shot_frames", defaults.min_shot_frames)))
    # 长空镜内部二次细切：低阈值只在这类镜头自己的区间里用（不会把全片切碎），
    # 切成多段之后每个动作才能单独配一条素材
    app.state.fine_shot_detector = PySceneShotDetector(
        threshold=float(detection.get("fine_threshold", defaults.fine_threshold)),
        min_frames=int(detection.get("fine_min_shot_frames", defaults.fine_min_shot_frames)))

    key = vision.current_api_key()
    if key:
        # 模型名显式给当前 provider 的：判类缓存 key 跟着模型走，换 provider 不复用旧判断
        classifier = MiMoShotClassifier(api_key=key, model=vision.current_model())
        # /match 复用同一份逐镜头分类缓存；同一条片子第二次不再调模型
        app.state.shot_classifier = CachedShotClassifier(
            classifier, settings.library_dir.parent / "shot_classifications.json",
            model=classifier.model)
    else:
        app.state.shot_classifier = None
