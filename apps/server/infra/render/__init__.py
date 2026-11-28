"""渲染。外面只 import 这里。"""

from .errors import GraphError
from .fonts import LocalFontProvider, prepare_fonts
from .graph import FilterGraph, build_graph
from .huazi import HuaziOverlayFactory
from .models import (
    BLUR_BG,
    CONTAIN_LETTERBOX,
    COVER_CROP,
    FIT_MODES,
    SOLID_BG,
    AssSpec,
    BaseSpec,
    BgmSpec,
    BrollSpec,
    Canvas,
    Material,
    RenderPlan,
    TextureOverlaySpec,
)
from .runner import FFmpegRenderer, RenderFailed, RenderProgress, RenderResult, render
from .textures import TextureOverlayFactory

__all__ = [
    "AssSpec",
    "BLUR_BG",
    "BaseSpec",
    "BgmSpec",
    "BrollSpec",
    "CONTAIN_LETTERBOX",
    "COVER_CROP",
    "Canvas",
    "FIT_MODES",
    "FFmpegRenderer",
    "FilterGraph",
    "GraphError",
    "HuaziOverlayFactory",
    "LocalFontProvider",
    "Material",
    "RenderFailed",
    "RenderPlan",
    "RenderProgress",
    "RenderResult",
    "SOLID_BG",
    "TextureOverlayFactory",
    "TextureOverlaySpec",
    "build_graph",
    "prepare_fonts",
    "render",
]
