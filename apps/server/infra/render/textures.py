"""把剪映粒子序列帧做成一小段透明 overlay 视频，供滤镜图叠加。

为什么先转视频而不是在滤镜图里直接吃 PNG 序列：
    · 滤镜图只认"一个输入路径"，图片序列需要 `-framerate` 这类输入参数；
    · 先转成 qtrle(.mov, argb) 小视频，滤镜图里就只是普通输入 + overlay；
    · 转好的放工作目录 `work/tex/` 里按参数缓存，同一行重渲不用再转。

素材来源是本机剪映缓存（`scripts/import_cut_textures.py` 拷出来的），
**只在本机自用，不进仓库、不随安装包分发**。找不到就直接返回 None，
渲染层退回纯 ASS 版本（会带一条中文提醒）。
"""

import subprocess
from pathlib import Path
from ..project.cache_fs import cache_key

from ..media.binaries import find_ffmpeg

#: 序列帧转 overlay 视频用的编码：qtrle 是少数能带 alpha 的常用编码。
OVERLAY_CODEC = ["-c:v", "qtrle", "-pix_fmt", "argb"]


class TextureOverlayFactory:
    """按 `TextureOverlaySpec` 生成 overlay 小视频；路径按参数缓存。"""

    def __init__(self, texture_root: Path, workdir: Path) -> None:
        self.texture_root = Path(texture_root).resolve()
        self.workdir = Path(workdir).resolve()
        self.cache_dir = self.workdir / "tex"
        self._done: dict[str, Path] = {}

    def __call__(self, overlay, fps: float) -> Path | None:
        key = self._key(overlay, fps)
        cached = self._done.get(key)
        if cached is not None:
            return cached
        texture_dir = self.texture_root / overlay.texture
        pattern = texture_dir / overlay.pattern
        if not texture_dir.is_dir() or not (texture_dir / (overlay.pattern % 0)).is_file():
            return None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target = self.cache_dir / f"{key}.mov"
        if not target.is_file():
            self._encode(overlay, pattern, target, fps)
        self._done[key] = target
        return target

    def _key(self, overlay, fps: float) -> str:
        raw = (f"{overlay.texture}|{overlay.sequence_frames}|{overlay.start_frame}|"
               f"{overlay.end_frame}|{overlay.width}|{overlay.height}|{fps}|"
               f"{getattr(overlay, 'blur', 0.0)}")
        return cache_key(raw, digest_len=16)

    def _encode(self, overlay, pattern: Path, target: Path, fps: float) -> None:
        """整段序列在 overlay 时长内播完 → 按成片帧率重采样 → 缩放到 box。"""
        overlay_sec = overlay.frame_count / fps
        source_rate = overlay.sequence_frames / max(overlay_sec, 0.001)
        parts = [f"fps={fps}", f"scale={overlay.width}:{overlay.height}:flags=lanczos",
                 "colorchannelmixer=aa=1.25"]
        blur = getattr(overlay, "blur", 0.0)
        if blur and blur > 0:
            parts.append(f"gblur=sigma={blur:g}")
        command = [
            str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
            "-framerate", f"{source_rate:.6f}", "-start_number", "0",
            "-i", str(pattern).replace("\\", "/"),
            "-vf", ",".join(parts),
            *OVERLAY_CODEC,
            str(target),
        ]
        subprocess.run(command, check=True, capture_output=True)
