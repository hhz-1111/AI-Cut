"""渲染计划的形状。外面只 import 这里。

这里只定义"要渲染成什么样"，不碰任何渲染引擎。
真正干活的实现在 infra/render（滤镜图、跑 ffmpeg）。
"""

from .assets import (
    MEDIA_AUDIO,
    MEDIA_VIDEO,
    AssetNotFound,
    AssetResolver,
    AssetWrongKind,
    MapAssetResolver,
    MediaDetails,
    MediaProbe,
    asset_id_of,
)
from .models import (
    BLUR_BG,
    CONTAIN_LETTERBOX,
    COVER_CROP,
    FIT_MODES,
    MAX_LOOP_TIMES,
    SOLID_BG,
    AssSpec,
    BaseSpec,
    BgmSpec,
    BrollSpec,
    Canvas,
    Material,
    RenderPlan,
    crop_offset,
    fill_target,
    fit_within,
    loop_times,
    pad_offset,
    seconds,
)
from .plan_from_timeline import plan_from_timeline, plan_warning_text
from .plan_result import PlanResult
from .rules import PlanWarning, TimelineToPlanError, check_unsupported

__all__ = [
    "AssetNotFound",
    "AssetResolver",
    "AssetWrongKind",
    "AssSpec",
    "BLUR_BG",
    "BaseSpec",
    "BgmSpec",
    "BrollSpec",
    "CONTAIN_LETTERBOX",
    "COVER_CROP",
    "Canvas",
    "FIT_MODES",
    "MAX_LOOP_TIMES",
    "MEDIA_AUDIO",
    "MEDIA_VIDEO",
    "MapAssetResolver",
    "Material",
    "MediaDetails",
    "MediaProbe",
    "PlanResult",
    "PlanWarning",
    "RenderPlan",
    "SOLID_BG",
    "TimelineToPlanError",
    "asset_id_of",
    "check_unsupported",
    "crop_offset",
    "fill_target",
    "fit_within",
    "loop_times",
    "pad_offset",
    "plan_from_timeline",
    "plan_warning_text",
    "seconds",
]
