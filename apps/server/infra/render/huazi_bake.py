"""带动画的花字：把逐字变换烘焙成帧序列（带 alpha 的视频）+ 最后一帧静止图。

为什么烘焙而不是在滤镜图里写时间表达式：
  · 预览和出片用**同一批数字**（`huazi_animation`），帧序列两边都能用，天然一致；
  · ffmpeg 的 scale/rotate/透明度都写表达式也能做，但表达式一长就容易出坑，
    而且这类动画只有入场那零点几秒，烘焙量不大。
  · 只烘焙动画段；动画播完用最后一帧当静止图，滤镜图里就是两路普通 overlay。

缓存：按"样式 + 文字 + 位置 + 动画预设 + 帧数 + fps + 版本"落一个目录，重渲直接复用。
"""

import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from ..project.cache_fs import cache_key

from ...domain.render.huazi_animation import motion_at, motions
from .huazi_chars import laid_out_rect


@dataclass(frozen=True)
class BakedHuazi:
    """烘焙结果：帧序列（动画段）+ 最后一帧静止图 + 裁切位置。"""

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
        return self.frames_dir / f"frame_{index:04d}.png"


class HuaziBaker:
    """逐字花字的动画烘焙器。"""

    def __init__(self, factory, chars, fps: Fraction) -> None:
        self.factory = factory
        self.chars = chars
        self.fps = fps

    def key_of(self, overlay, preset) -> str:
        raw = (f"{self.factory.revision}|{overlay.style_id}|{overlay.text}|"
               f"{overlay.ink_height:.3f}|{overlay.x},{overlay.y}|"
               f"{overlay.canvas_w}x{overlay.canvas_h}|{overlay.font}|"
               f"{preset.id}|{overlay.animation_frames}|{self.fps}|"
               f"{getattr(overlay, 'width_scale', 1.0):.4f}|"
               f"{getattr(overlay, 'letter_spacing', 0.0):.3f}|"
               f"{self.factory.texture_digest(self.factory.style_of(overlay))}")
        return cache_key(raw, digest_len=16)

    def dir_of(self, key: str) -> Path:
        return self.factory.cache_dir / "baked" / key

    def cached(self, overlay, preset) -> BakedHuazi | None:
        """只查缓存，不现烘；预览接口靠它决定"要不要踢后台任务"。"""
        key = self.key_of(overlay, preset)
        return self._existing(self.dir_of(key), key, overlay.animation_frames)

    def bake(self, overlay, preset) -> BakedHuazi | None:
        """烘焙一次；动画帧数 <=0 / 画不出来返回 None（调用方退回整行 PNG）。"""
        frames = overlay.animation_frames
        if frames <= 0:
            return None
        sprites = self.chars.sprites(overlay)
        if not sprites:
            return None
        # 空格这类没有墨迹的字 sprite 是 None，按字序把变换对齐
        plans = motions(preset, overlay.text, frames, overlay.ink_height)
        # 行中心用"所有字外框并集的中心"（和整行渲染的字框中心一致）
        base = [sprite for sprite in sprites if sprite is not None]
        center = ((min(s.rect[0] for s in base) + max(s.rect[0] + s.rect[2] for s in base)) / 2.0,
                  (min(s.rect[1] for s in base) + max(s.rect[1] + s.rect[3] for s in base)) / 2.0)
        width_scale = float(getattr(overlay, "width_scale", 1.0) or 1.0)
        params = (center[0], width_scale,
                  float(getattr(overlay, "letter_spacing", 0.0) or 0.0))
        count = len(overlay.text)
        pairs = []
        for index, sprite in enumerate(sprites):
            if sprite is None:
                continue
            rect = laid_out_rect(sprite.rect, index, count, params)
            pairs.append((sprite, plans[index], rect))
        if not pairs:
            return None
        width_scale = float(getattr(overlay, "width_scale", 1.0) or 1.0)
        group = _is_group(preset)
        group_center = _center_of(pairs) if group else (0.0, 0.0)
        key = self.key_of(overlay, preset)
        root = self.dir_of(key)
        baked = self._existing(root, key, frames)
        if baked is not None:
            return baked
        left, top, width, height = _region_of(pairs, frames, group,
                                              group_center)
        left, top, width, height = _clip_to_canvas(
            (left, top, width, height), overlay.canvas_w, overlay.canvas_h)
        if width <= 0 or height <= 0:
            return None
        _write_region(root, left, top, width, height)
        frames_dir = root / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        # 最后一帧和定格图直接用**整行渲染图**裁出来：加不加动画，定下来长得一样
        line_path = self.factory(overlay)
        for frame in range(frames):
            if frame == frames - 1 and line_path is not None:
                image = _line_crop(line_path, (left, top, width, height))
            else:
                image = _composite(pairs, frame, (left, top, width, height),
                                   overlay.ink_height, group, group_center,
                                   width_scale)
            if image is None:
                return None
            if not _write_png(frames_dir / f"frame_{frame:04d}.png", image):
                return None
        still = (_line_crop(line_path, (left, top, width, height))
                 if line_path is not None else
                 _composite(pairs, frames, (left, top, width, height),
                            overlay.ink_height, group, group_center,
                            width_scale))
        still_path = root / "still.png"
        if not _write_png(still_path, still):
            return None
        video = root / "seq.mov"
        if not self._encode(frames_dir, video, frames):
            return None
        return BakedHuazi(key=key, frames_dir=frames_dir, frame_count=frames,
                          still_path=still_path, video_path=video,
                          left=left, top=top, width=width, height=height)

    def _existing(self, root: Path, key: str, frames: int) -> BakedHuazi | None:
        marker = root / "region.json"
        if not (root / "seq.mov").is_file() or not (root / "still.png").is_file():
            return None
        if not marker.is_file():
            return None
        import json

        region = json.loads(marker.read_text(encoding="utf-8"))
        return BakedHuazi(key=key, frames_dir=root / "frames", frame_count=frames,
                          still_path=root / "still.png",
                          video_path=root / "seq.mov",
                          left=region["left"], top=region["top"],
                          width=region["width"], height=region["height"])

    def _encode(self, frames_dir: Path, video: Path, frames: int) -> bool:
        """帧序列 → 带 alpha 的 quicktime（qtrle，无损 alpha）。"""
        if not self.factory.ffmpeg:
            return False
        rate = (f"{self.fps.numerator}/{self.fps.denominator}"
                if self.fps.denominator != 1 else str(self.fps.numerator))
        command = [
            self.factory.ffmpeg, "-y", "-loglevel", "error",
            "-framerate", rate,
            "-i", str(frames_dir / "frame_%04d.png"),
            "-frames:v", str(frames), "-c:v", "qtrle", "-pix_fmt", "argb",
            str(video),
        ]
        done = subprocess.run(command, capture_output=True, text=True)
        return done.returncode == 0 and video.is_file()


def _line_crop(line_path: Path, region: tuple[int, int, int, int]):
    """整行渲染图 → 裁出这一块（越界补透明），用作"定下来"的那一帧。"""
    import numpy as np

    image = _read_png(line_path)
    if image is None:
        return None
    left, top, width, height = region
    out = np.zeros((height, width, 4), np.float32)
    src_left, src_top = max(left, 0), max(top, 0)
    dst_left, dst_top = max(-left, 0), max(-top, 0)
    rows = min(height - dst_top, image.shape[0] - src_top)
    cols = min(width - dst_left, image.shape[1] - src_left)
    if rows > 0 and cols > 0:
        out[dst_top:dst_top + rows, dst_left:dst_left + cols] = \
            image[src_top:src_top + rows, src_left:src_left + cols]
    return out


def _write_region(root: Path, left: int, top: int, width: int, height: int) -> None:
    import json

    root.mkdir(parents=True, exist_ok=True)
    (root / "region.json").write_text(
        json.dumps({"left": left, "top": top, "width": width, "height": height}),
        encoding="utf-8")


def _is_group(preset) -> bool:
    """整句动画（弹入/缩放/弹簧/滑动）：缩放和旋转要**整行一起**做，不能每字各转各的。

    逐字预设（波浪/跃进）和打字机/粒子扫过是每个字自己的事，按字算。
    """
    if getattr(preset, "per_char", None) is not None:
        return False
    if getattr(preset, "char_reveal", False):
        return False
    if getattr(preset, "texture", None) is not None:
        return False
    if getattr(preset, "particles", None) is not None:
        return False
    return True


def _clip_to_canvas(region: tuple[int, int, int, int], canvas_w: int,
                    canvas_h: int) -> tuple[int, int, int, int]:
    """裁到画布内：放大 10 倍的动画帧只在画布看得见的那块有内容，别烘一张超大图。"""
    left, top, width, height = region
    right, bottom = left + width, top + height
    left, top = max(left, 0), max(top, 0)
    right, bottom = min(right, canvas_w), min(bottom, canvas_h)
    return left, top, max(right - left, 0), max(bottom - top, 0)


def _center_of(pairs) -> tuple[float, float]:
    """整行的中心（所有字外框并集的中心），整句动画绕它缩放/旋转。"""
    left = min(rect[0] for _, _, rect in pairs)
    top = min(rect[1] for _, _, rect in pairs)
    right = max(rect[0] + rect[2] for _, _, rect in pairs)
    bottom = max(rect[1] + rect[3] for _, _, rect in pairs)
    return (left + right) / 2.0, (top + bottom) / 2.0


def _scale_around(center: tuple[float, float], point: tuple[float, float],
                  scale: float, rotate: float) -> tuple[float, float]:
    """把点绕 `center` 缩放 + 旋转（整句动画用）。"""
    import math

    rel_x, rel_y = point[0] - center[0], point[1] - center[1]
    rel_x, rel_y = rel_x * scale, rel_y * scale
    if rotate:
        theta = math.radians(rotate)
        cos, sin = math.cos(theta), math.sin(theta)
        rel_x, rel_y = rel_x * cos - rel_y * sin, rel_x * sin + rel_y * cos
    return center[0] + rel_x, center[1] + rel_y


def _region_of(pairs, frames: int, group: bool = False,
               group_center: tuple[float, float] = (0.0, 0.0),
               ) -> tuple[int, int, int, int]:
    """所有帧里这些字会出现的外框（含位移/缩放/旋转），裁一块最小的画布去烘焙。"""
    left = top = 10 ** 9
    right = bottom = -10 ** 9
    for frame in range(frames + 1):
        for _sprite, samples, rect in pairs:
            motion = motion_at(samples, frame)
            x, y, width, height = rect
            half_w = width * motion.scale / 2.0
            half_h = height * motion.scale / 2.0
            cx, cy = x + width / 2.0, y + height / 2.0
            if group:
                cx, cy = _scale_around(group_center, (cx, cy), motion.scale,
                                       motion.rotate)
            cx += motion.dx
            cy += motion.dy
            left = min(left, cx - half_w)
            top = min(top, cy - half_h)
            right = max(right, cx + half_w)
            bottom = max(bottom, cy + half_h)
    padding = 4
    return (int(round(left)) - padding, int(round(top)) - padding,
            int(round(right - left)) + 2 * padding,
            int(round(bottom - top)) + 2 * padding)


def _composite(pairs, frame: int, region: tuple[int, int, int, int],
               ink_height: float, group: bool = False,
               group_center: tuple[float, float] = (0.0, 0.0),
               width_scale: float = 1.0):
    """一帧：把每个字按变换贴进裁切画布（直通 alpha 合成）。

    整句动画把每个字的位置绕行中心变换（和剪映一致：整行一起放大/旋转）；
    逐字动画每个字绕自己的中心变换。
    """
    import numpy as np

    left, top, width, height = region
    canvas = np.zeros((height, width, 4), np.float32)
    layer_count = max(len(sprite.layers) for sprite, _, _ in pairs)
    # 按层叠（先铺所有字的第 1 层、再第 2 层…），和整行渲染的顺序一致
    for layer_index in range(layer_count):
        for sprite, samples, rect in pairs:
            motion = motion_at(samples, frame)
            source = (sprite.layers[layer_index]
                      if layer_index < len(sprite.layers) else sprite.layers[0])
            image = _read_png(source)
            if image is None:
                continue
            image = _transformed(image, motion, ink_height, width_scale)
            x, y = _sprite_origin(rect, image, motion, group, group_center)
            _blend(canvas, image, int(round(x - left)), int(round(y - top)))
    return canvas


def _sprite_origin(rect, image, motion, group: bool,
                   group_center: tuple[float, float]) -> tuple[float, float]:
    """这一帧这个字贴到哪（整句动画绕行中心，逐字动画绕字自己中心）。"""
    x, y, width, height = rect
    cx, cy = x + width / 2.0, y + height / 2.0
    if group:
        cx, cy = _scale_around(group_center, (cx, cy), motion.scale, motion.rotate)
    cx += motion.dx
    cy += motion.dy
    return cx - image.shape[1] / 2.0, cy - image.shape[0] / 2.0


def _transformed(image, motion, ink_height: float, width_scale: float = 1.0):
    """横向缩放（行样式 ScaleX）+ 动画缩放/旋转/透明度。"""
    import cv2

    scale_x = motion.scale * width_scale
    if abs(scale_x - 1.0) > 1e-6 or motion.scale != 1.0:
        width = max(1, int(round(image.shape[1] * scale_x)))
        height = max(1, int(round(image.shape[0] * motion.scale)))
        image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    if motion.rotate:
        matrix = cv2.getRotationMatrix2D((image.shape[1] / 2.0, image.shape[0] / 2.0),
                                         motion.rotate, 1.0)
        image = cv2.warpAffine(image, matrix, (image.shape[1], image.shape[0]),
                               flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_CONSTANT,
                               borderValue=(0, 0, 0, 0))
    if motion.alpha < 1.0:
        image = image.copy()
        image[:, :, 3] *= max(0.0, motion.alpha)
    return image


def _blend(canvas, image, left: int, top: int) -> None:
    """直通 alpha 叠加（越界裁掉）。"""
    src_left, src_top = max(-left, 0), max(-top, 0)
    dst_left, dst_top = max(left, 0), max(top, 0)
    rows = min(image.shape[0] - src_top, canvas.shape[0] - dst_top)
    cols = min(image.shape[1] - src_left, canvas.shape[1] - dst_left)
    if rows <= 0 or cols <= 0:
        return
    source = image[src_top:src_top + rows, src_left:src_left + cols]
    target = canvas[dst_top:dst_top + rows, dst_left:dst_left + cols]
    alpha = source[:, :, 3:4]
    target[:, :, :3] = source[:, :, :3] * alpha + target[:, :, :3] * (1 - alpha)
    target[:, :, 3:4] = alpha + target[:, :, 3:4] * (1 - alpha)


def _read_png(path: Path):
    import cv2
    import numpy as np

    if not Path(path).is_file():
        return None
    binary = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(binary, cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    # 磁盘上是 BGRA，合成里统一按 RGBA 算（不转回来红蓝会反）
    rgba = cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA)
    return rgba.astype(np.float32) / 255.0


def _write_png(path: Path, rgba) -> bool:
    import cv2
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    bgra = (np.clip(rgba, 0, 1) * 255).astype(np.uint8)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(bgra, cv2.COLOR_RGBA2BGRA))
    if not ok:
        return False
    path.write_bytes(buffer.tobytes())
    return True
