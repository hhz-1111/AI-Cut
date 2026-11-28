"""花字 PNG 的栅格器：文字 + 样式 → 一张整画布透明 PNG（按参数缓存）。

为什么整画布：花字自带多层偏移/外扩，位置和字高都算在域内（`huazi_layout`），
整画布 PNG 在滤镜图里就只是 `overlay=0:0`，和角标那套写法完全一致；
预览也能原样贴上去，不用前端再算一遍偏移。

依赖不上就退：没有 cv2 / 找不到字体 / 找不到 ffmpeg 时 `available()` 为 False，
渲染层丢掉花字、退回普通字幕并给中文提醒（不能因为花字把整个出片搞挂）。
"""

from pathlib import Path
from ..project.cache_fs import cache_key

from ...domain.subtitle import SDF_KIND, TEXTSTYLE_KIND
from ...domain.subtitle.fonts import available_fonts
from ..media.binaries import find_ffmpeg
from . import huazi_sdf, huazi_textstyle

#: 算法改了就要升版本，否则旧缓存图会被当新图复用
HUAZI_REVISION = "h25"


def _needs_layout(overlay) -> bool:
    """花字一律按逐字拼回。

    整行栅格器在高版本里有字号/换行差异：一选花字，字幕会被缩小或两行挤乱。
    逐字拼回是按每行自己的墨迹高排的，和普通 ASS 观感一致；性能差一点，
    但花字本来就是少数行，稳比快重要。
    """
    return True


class HuaziOverlayFactory:
    """把 `HuaziOverlaySpec` 栅格成 PNG；同一个参数只算一次。"""

    revision = HUAZI_REVISION

    def __init__(self, catalog, fonts_root: Path, cache_dir: Path,
                 ffmpeg: str | None = None, texture_root: Path | None = None) -> None:
        self.catalog = catalog
        self.fonts_root = Path(fonts_root)
        self.cache_dir = Path(cache_dir)
        self.ffmpeg = ffmpeg or self._find_ffmpeg()
        self.texture_root = Path(texture_root) if texture_root else None
        self._done: dict[str, Path] = {}
        self._masters: dict[tuple[str, str], object] = {}
        self._reason = ""

    def available(self) -> bool:
        """有样式表、有字体、能跑 ffmpeg 才可用；否则给一句中文原因。"""
        if self.catalog is None or self.catalog.is_empty:
            self._reason = "没有花字样式表"
            return False
        if not self.ffmpeg:
            self._reason = "找不到 ffmpeg，花字画不出来"
            return False
        try:
            import cv2  # noqa: F401
            import numpy  # noqa: F401
        except ImportError:
            self._reason = "这台机器没装 opencv（花字要用它栅格图像）"
            return False
        return True

    def reason(self) -> str:
        return self._reason

    def __call__(self, overlay) -> Path | None:
        if not self.available():
            return None
        key = self.key_of(overlay)
        cached = self._done.get(key)
        if cached is not None:
            return cached
        target = self.cache_dir / f"{key}.png"
        if not target.is_file():
            if not self._render_to(overlay, target):
                return None
        self._done[key] = target
        return target

    def key_of(self, overlay) -> str:
        raw = (f"{HUAZI_REVISION}|{overlay.style_id}|{overlay.text}|"
               f"{overlay.ink_height:.3f}|{overlay.x}|{overlay.y}|"
               f"{overlay.canvas_w}x{overlay.canvas_h}|{getattr(overlay, 'font', '')}|"
               f"{getattr(overlay, 'width_scale', 1.0):.4f}|"
               f"{getattr(overlay, 'letter_spacing', 0.0):.3f}|"
               f"{self.texture_digest(self.style_of(overlay))}")
        return cache_key(raw, digest_len=16)

    def _render_to(self, overlay, target: Path) -> bool:
        import cv2
        import numpy as np

        style = self.style_of(overlay)
        if style is None:
            return False
        font_file = self.font_file_of(getattr(overlay, "font", "") or style.font)
        if font_file is None:
            return False
        image = self._render(overlay, style, font_file)
        if image is None:
            return False
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        rgba = (np.clip(image, 0, 1) * 255).astype(np.uint8)
        return huazi_sdf.write_image(target, cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))

    def texture_digest(self, style) -> str:
        """这套样式用到的贴图素材指纹（大小 + 修改时间）。

        素材缺了会退化成"没有裂纹/光泽"的图，如果缓存键不含素材状态，
        用户把素材放回来之后还会一直用旧图——所以指纹要进键。
        """
        if self.texture_root is None or style is None:
            return "none"
        parts = []
        for layer in style.layers:
            texture = getattr(layer, "texture", "")
            if not texture:
                continue
            path = self.texture_root / texture
            if not path.is_file():
                parts.append(f"{texture}:missing")
                continue
            stat = path.stat()
            parts.append(f"{texture}:{stat.st_size}:{stat.st_mtime_ns}")
        if not parts:
            return "none"
        return cache_key("|".join(sorted(parts)), digest_len=12)

    def missing_textures(self, overlay) -> list[str]:
        """这套花字引用的贴图素材，本机缺哪些（缺了裂纹/光斑会静默消失）。"""
        style = self.style_of(overlay)
        if style is None or self.texture_root is None:
            return []
        missing = []
        for layer in style.layers:
            texture = getattr(layer, "texture", "")
            if texture and not (self.texture_root / texture).is_file():
                missing.append(texture)
        return sorted(set(missing))

    def style_of(self, overlay):
        try:
            return self.catalog.get(overlay.style_id)
        except ValueError:
            return None

    def _render(self, overlay, style, font_file: Path):
        master = self.master_of(overlay.text, font_file)
        canvas = (overlay.canvas_w, overlay.canvas_h)
        center = (overlay.x, overlay.y)
        if _needs_layout(overlay):
            from .huazi_chars import HuaziCharFactory, compose_line

            return compose_line(HuaziCharFactory(self), overlay)
        if style.kind == TEXTSTYLE_KIND:
            return huazi_textstyle.render(master, style.params, overlay.ink_height,
                                          center, canvas)
        if style.kind != SDF_KIND:
            return None
        return huazi_sdf.render(master, style, overlay.ink_height, center, canvas,
                                self.texture_root)

    def master_of(self, text: str, font_file: Path):
        key = (text, str(font_file))
        master = self._masters.get(key)
        if master is None:
            master = huazi_sdf.master_distance(text, font_file, self.ffmpeg)
            self._masters[key] = master
        return master

    def font_file_of(self, label: str) -> Path | None:
        choice = next((item for item in available_fonts() if item.label == label), None)
        if choice is None or not choice.file:
            return None
        path = self.fonts_root / choice.file
        return path if path.is_file() else None

    def _find_ffmpeg(self) -> str | None:
        try:
            return str(find_ffmpeg())
        except Exception:  # noqa: BLE001 —— 找不到就是不可用，别在装配阶段炸
            return None
