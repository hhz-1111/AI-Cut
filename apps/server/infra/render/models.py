"""旧地址，转发用。

施工单已经搬到 `server.domain.render.models` —— 它描述的是"成片长什么样"，
属于业务，不属于渲染引擎。这里保留转发，是为了不打断已有的 import。

新代码请直接从 `server.domain.render` 里拿。
"""

from ...domain.render.models import (  # noqa: F401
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
    TextureOverlaySpec,
    crop_offset,
    fill_target,
    fit_within,
    loop_times,
    pad_offset,
    seconds,
)
