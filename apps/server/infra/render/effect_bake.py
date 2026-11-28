"""整行特效的烘焙器：一行字幕 → 逐帧 RGBA（动画段）+ 最后一帧定格图 + qtrle mov。

为什么烘焙而不是在滤镜图里写表达式：这俩效果是逐像素的（遮罩/高斯/滤色），
滤镜图表达不了；烘焙成带 alpha 的帧序列后，出片就只是普通 overlay，预览也吃同一批帧。

缓存：按"特效参数 + 文字 + 样式 + 位置 + 画布 + 帧数 + 帧率 + 花字/素材指纹"落一个目录，
同一行重渲直接复用（出片和预览共用）。
"""

import json
import subprocess
import threading
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from ..project.cache_fs import cache_key


from .effect_cpu import CpuNumpyRenderer
from .effect_text import highlights_key, write_png

#: 算法/合成顺序改了就要升版本（进缓存键，和花字的 HUAZI_REVISION 一个道理）。
#: fx2：字框各向异性、粒子 y 翻转、辉光保光 + ROI 步长补偿、冰雪整行框/位移/辉光 gamma。
#: fx3：采样口径改成 GPU 纹素中心、RGB 分离按参考置 0、行宽补字距。
#: fx4：文字层背景从 gray 改 rgb24 —— 之前 ass 画在灰底上会把逐字颜色丢成灰。
#: fx5：普通特效行恢复灰底老路径。
#: fx6：所有特效行都用彩色底文字层 —— fx5 会把红描边洗成白描边；粒子/辉光只吃 alpha。
EFFECT_REVISION = "fx6"

#: 烘焙输出的帧文件名模板；mov 编码和预览取帧共用
FRAME_PATTERN = "frame_%04d.png"


@dataclass(frozen=True)
class BakedRowEffect:
    key: str
    frames_dir: Path
    frame_count: int
    still_path: Path
    video_path: Path
    left: int
    top: int
    width: int
    height: int

    def frame_path(self, index: int) -> Path:
        return self.frames_dir / (FRAME_PATTERN % index)


class RowEffectBaker:
    """把 `RowEffectSpec` 烘焙成帧序列；按参数缓存，线程内只算一次。"""

    revision = EFFECT_REVISION

    def __init__(self, catalog, text_layers, assets, cache_dir,
                 ffmpeg: str | None = None, renderer=None) -> None:
        self.catalog = catalog
        self.text_layers = text_layers
        self.assets = assets
        self.cache_dir = Path(cache_dir)
        self.ffmpeg = ffmpeg or self._find_ffmpeg()
        self.renderer = renderer or CpuNumpyRenderer(text_layers, assets)
        self._done: dict[str, BakedRowEffect] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._reason = ""
        # 预览队列：请求只查缓存/踢后台，不等烘焙（见 effect_preview_queue.py）
        from .effect_preview_queue import PreviewBakeQueue

        self.preview = PreviewBakeQueue(self)

    def available(self) -> bool:
        if self.catalog is None or self.catalog.is_empty:
            self._reason = "没有整行特效参数表（config/text_effects.json）"
            return False
        if not self.ffmpeg:
            self._reason = "找不到 ffmpeg，整行特效画不出来"
            return False
        try:
            import cv2  # noqa: F401
            import numpy  # noqa: F401
        except ImportError:
            self._reason = "这台机器没装 opencv（整行特效要用它画图）"
            return False
        if not self.text_layers.renderer.available():
            self._reason = "文字层栅格不可用（缺 ffmpeg）"
            return False
        return True

    def reason(self) -> str:
        return self._reason

    def missing_assets(self, spec) -> list[str]:
        preset = self.catalog.get(spec.effect_id)
        return self.assets.missing(preset)

    def bake(self, spec, fps: Fraction) -> BakedRowEffect | None:
        preset = self.catalog.get(spec.effect_id)
        key = self.key_of(spec, preset, fps)
        lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            cached = self._existing(key, spec)
            if cached is not None:
                return cached
            if self.assets.missing(preset):
                return None
            frames = self.renderer.frames(preset, spec)
            return self._write(key, spec, frames, fps)

    def key_of(self, spec, preset, fps: Fraction) -> str:
        raw = "|".join([
            EFFECT_REVISION, spec.effect_id, preset.digest(),
            self.assets.digest(preset),
            spec.text, spec.style.font if hasattr(spec.style, "font") else "",
            _style_key(spec.style),
            f"{spec.ink_height:.3f}", f"{spec.x},{spec.y}",
            f"{spec.canvas_w}x{spec.canvas_h}",
            f"{spec.anim_frames}", f"{fps.numerator}/{fps.denominator}",
            _progress_key(spec),
            _huazi_key(spec, self.text_layers),
            highlights_key(getattr(spec, "highlight", ())),
        ])
        return cache_key(raw, digest_len=16)

    def _existing(self, key: str, spec) -> BakedRowEffect | None:
        root = self.cache_dir / key
        marker = root / "region.json"
        if not (root / "seq.mov").is_file() or not (root / "still.png").is_file():
            return None
        if not marker.is_file():
            return None
        region = json.loads(marker.read_text(encoding="utf-8"))
        frames = int(region.get("frames") or 0)
        frames_dir = root / "frames"
        if frames <= 0 or not (frames_dir / (FRAME_PATTERN % (frames - 1))).is_file():
            return None  # 帧被清过/没写全：重新烘，别让预览 404
        return BakedRowEffect(
            key=key, frames_dir=root / "frames",
            frame_count=int(region.get("frames") or (spec.anim_frames + 1)),
            still_path=root / "still.png", video_path=root / "seq.mov",
            left=region["left"], top=region["top"],
            width=region["width"], height=region["height"])

    def _write(self, key: str, spec, frames, fps: Fraction) -> BakedRowEffect | None:
        """边渲染边落盘：一帧 1080p RGBA 就 33MB，全存内存会把进程顶到 1.5GB（审计 P1-6）。"""
        root = self.cache_dir / key
        frames_dir = root / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        for image in frames:
            if image is None:
                return None
            if not write_png(frames_dir / (FRAME_PATTERN % count), image):
                return None
            count += 1
        if count == 0:
            return None
        still = frames_dir / (FRAME_PATTERN % (count - 1))
        (root / "still.png").write_bytes(still.read_bytes())
        _write_region(root, count, spec)
        video = root / "seq.mov"
        if not self._encode(frames_dir, video, count, fps):
            return None
        baked = BakedRowEffect(key=key, frames_dir=frames_dir, frame_count=count,
                               still_path=root / "still.png", video_path=video,
                               left=0, top=0, width=spec.canvas_w, height=spec.canvas_h)
        self._done[key] = baked
        return baked

    def _encode(self, frames_dir: Path, video: Path, count: int,
                fps: Fraction) -> bool:
        if not self.ffmpeg:
            return False
        rate = (f"{fps.numerator}/{fps.denominator}"
                if fps.denominator != 1 else str(fps.numerator))
        command = [self.ffmpeg, "-y", "-loglevel", "error",
                   "-framerate", rate, "-start_number", "0",
                   "-i", str(frames_dir / FRAME_PATTERN),
                   "-frames:v", str(count), "-c:v", "qtrle", "-pix_fmt", "argb",
                   str(video)]
        done = subprocess.run(command, capture_output=True, text=True)
        return done.returncode == 0 and video.is_file()

    def _find_ffmpeg(self) -> str | None:
        try:
            from ..media.binaries import find_ffmpeg

            return str(find_ffmpeg())
        except Exception:  # noqa: BLE001 —— 找不到就是不可用
            return None


def _progress_key(spec) -> str:
    """预览非均匀进度要进缓存键，否则不同采样会共用一份帧。"""
    if not spec.preview_progress:
        return "uniform"
    return ",".join(f"{value:.6f}" for value in spec.preview_progress)


def _style_key(style) -> str:
    fields = ("font", "size", "primary_color", "outline_color", "outline_width",
              "shadow_depth", "bold", "x", "y", "width_scale", "letter_spacing")
    return "|".join(str(getattr(style, field, "")) for field in fields)


def _huazi_key(spec, text_layers) -> str:
    """花字图参与整行特效时，缓存键要带花字自己的键（版本 + 字距/字宽 + 贴图指纹）。"""
    huazi = spec.huazi
    if huazi is None:
        return "plain"
    factory = getattr(text_layers, "huazi_factory", None)
    if factory is None:
        return "no-factory"
    try:
        return factory.key_of(huazi)
    except Exception:  # noqa: BLE001 —— 花字栅格器坏了也照常烘，只是键退化成弱指纹
        return f"{huazi.style_id}:{huazi.ink_height:.3f}:{huazi.text}"


def _write_region(root: Path, frames: int, spec) -> None:
    (root / "region.json").write_text(
        json.dumps({"left": 0, "top": 0, "width": spec.canvas_w,
                    "height": spec.canvas_h, "frames": frames}),
        encoding="utf-8")
