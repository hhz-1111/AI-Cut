"""逐字花字栅格：一行文字 → 每个字一张小 PNG（带外扩余量）。

为什么要有它：花字要能叠**逐字字体动画**（剪映里花字和动画是两层独立素材），
整行一张 PNG 就没法让每个字单独动。逐字画还有一个好处：和剪映引擎一致——
引擎就是一个字一个四边形、各画各的层，所以字与字重叠处"后画的盖先画的"。

坐标口径（踩过的坑）：
  · 字的位置不能按"墨迹列投影"切：汉字贴得紧时会把相邻字的笔画算进来，
    逐字图的左右边界就不对，拼回去会出现双重描边。这里改成**按前缀渲染**：
    画 "让"、"让身"、"让身材"… 每次新冒出来的墨迹就是当前字的真实字宽。
  · 字号必须用**整行算出来的字号**，不能每个字各自反推（否则字宽和整行渲染对不上）。
  · 渐变/贴图按"这个字在整行里的位置"算（`window_uv`），不这么干位置会整体错。
"""

from dataclasses import dataclass
from pathlib import Path
from ..project.cache_fs import cache_key

from . import huazi_sdf, huazi_textstyle


@dataclass(frozen=True)
class HuaziSprite:
    """一个字的小图：`rect` 是它在画布里的位置（左上角 + 宽高）。

    `layers` 是按层拆的图（第 1 层在最底下）。逐字动画要按层合成，
    否则后一个字的阴影会盖住前一个字的填充，看着像挤在一起。
    """

    char: str
    index: int
    rect: tuple[int, int, int, int]
    layers: tuple[Path, ...]

    @property
    def path(self) -> Path:
        """第一层（TextStyle 类只有一层，等于整张图）。"""
        return self.layers[0]


class HuaziCharFactory:
    """逐字栅格器：按「样式 + 字 + 行内位置」缓存。"""

    def __init__(self, factory) -> None:
        self.factory = factory

    def available(self) -> bool:
        return self.factory.available()

    def sprites(self, overlay) -> list[HuaziSprite | None] | None:
        """一行 → 每个字一个 sprite（空格这类没墨迹的字是 None）。

        不支持/画不出来返回 None（调用方退回整行 PNG）。
        """
        style = self.factory.style_of(overlay)
        if style is None:
            return None
        font_file = self.factory.font_file_of(getattr(overlay, "font", "") or style.font)
        if font_file is None:
            return None
        geometry = self._geometry_of(overlay, font_file)
        if geometry is None:
            return None
        boxes, line_box, font_px = geometry
        sprites: list[HuaziSprite | None] = []
        for index, (char, box) in enumerate(zip(overlay.text, boxes)):
            if box is None:
                sprites.append(None)
                continue
            sprite = self._sprite_of(overlay, style, font_file, char, index, box,
                                     line_box, font_px)
            if sprite is None:
                return None
            sprites.append(sprite)
        return sprites

    def _geometry_of(self, overlay, font_file):
        """(每个字的墨迹框, 整行墨迹框, 字号)。字框按前缀渲染求，见模块说明。"""
        full = self.factory.master_of(overlay.text, font_file)
        _, line_box, font_px = huazi_sdf.line_boxes(
            full, overlay.ink_height, (overlay.x, overlay.y),
            (overlay.canvas_w, overlay.canvas_h))
        full_field = huazi_sdf.distance_at(full, font_px)
        full_ink = huazi_sdf.ink_box(full_field)
        # 前缀渲染是"从 0 坐标开始"的，要加上这一行在画布里的落点
        dx, dy = line_box[0] - full_ink[0], line_box[1] - full_ink[1]
        boxes: list[tuple[int, int, int, int] | None] = []
        previous_right = 0
        for end in range(1, len(overlay.text) + 1):
            prefix = self.factory.master_of(overlay.text[:end], font_file)
            field = huazi_sdf.distance_at(prefix, font_px)
            box = _ink_after(field, previous_right)
            if box is not None:
                box = (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
            boxes.append(box)
            previous_right = box[2] - dx if box else previous_right
        if len(boxes) != len(overlay.text):
            return None
        return boxes, line_box, font_px

    def _sprite_of(self, overlay, style, font_file, char, index, box,
                   line_box, font_px) -> HuaziSprite | None:
        margin = int(round(overlay.ink_height * 0.55)) + 2
        left, top, right, bottom = box
        width = max(right - left, 1) + 2 * margin
        height = max(bottom - top, 1) + 2 * margin
        key = self._key_of(overlay, style, char, box, line_box, width, height)
        folder = self.factory.cache_dir / "chars"
        count = 1 if style.kind == "textstyle" else max(len(style.layers), 1)
        targets = [folder / f"{key}-l{layer}.png" for layer in range(count)]
        if not all(path.is_file() for path in targets):
            if not self._write(targets, overlay, style, font_file, char, index, box,
                               line_box, width, height, margin, font_px):
                return None
        rect = (left - margin, top - margin, width, height)
        return HuaziSprite(char=char, index=index, rect=rect,
                           layers=tuple(targets))

    def _write(self, targets, overlay, style, font_file, char, index, box, line_box,
               width, height, margin, font_px) -> bool:
        import cv2
        import numpy as np

        master = self.factory.master_of(char, font_file)
        # 用"字的墨迹框"对齐：整行里这个字的墨迹左上角落在 box 左上角
        center = (margin + (box[2] - box[0]) / 2.0, margin + (box[3] - box[1]) / 2.0)
        if style.kind == "textstyle":
            images = [huazi_textstyle.render(
                master, style.params, overlay.ink_height, center, (width, height),
                line_window=line_box, origin=(box[0] - margin, box[1] - margin),
                font_px=font_px)]
        else:
            window = {"origin": (box[0] - margin, box[1] - margin),
                      "line": line_box, "glyph": box}
            images = huazi_sdf.render_layers(
                master, style, overlay.ink_height, center, (width, height),
                self.factory.texture_root, window=window,
                texture_offsets=self._offsets_of(style, index), font_px=font_px)
        if not images:
            return False
        targets[0].parent.mkdir(parents=True, exist_ok=True)
        for target, image in zip(targets, images):
            rgba = (np.clip(image, 0, 1) * 255).astype(np.uint8)
            if not huazi_sdf.write_image(target,
                                         cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)):
                return False
        return True

    def _offsets_of(self, style, index: int):
        offsets = getattr(style, "texture_offsets", ())
        if not offsets:
            return None
        return (offsets[index % len(offsets)],)

    def _key_of(self, overlay, style, char, box, line_box, width, height) -> str:
        raw = (f"{self.factory.revision}|{overlay.style_id}|{style.kind}|{char}|"
               f"{overlay.ink_height:.3f}|{box}|{line_box}|{width}x{height}|"
               f"{getattr(overlay, 'font', '')}|"
               f"{self.factory.texture_digest(style)}")
        return cache_key(raw, digest_len=16)


def _ink_after(field, left: int):
    """前缀画面上、`left` 列之后新出现的墨迹框（= 当前字的真实字宽）。"""
    import numpy as np

    inside = field < 0
    if left >= inside.shape[1]:
        return None
    sub = inside[:, left:]
    ys, xs = np.where(sub)
    if len(ys) == 0:
        return None
    return (left + int(xs.min()), int(ys.min()),
            left + int(xs.max()) + 1, int(ys.max()) + 1)


def layout_params(overlay, line_box):
    """(行中心 x, 横向缩放, 字距像素)：整行样式的 ScaleX / 字距要作用到花字上。"""
    center_x = (line_box[0] + line_box[2]) / 2.0
    width_scale = float(getattr(overlay, "width_scale", 1.0) or 1.0)
    spacing = float(getattr(overlay, "letter_spacing", 0.0) or 0.0)
    return center_x, width_scale, spacing


def laid_out_rect(rect, index: int, count: int, params) -> tuple[int, int, int, int]:
    """一个字的外框按行样式变换：横向缩放绕行中心 + 字距把后面的字往后推。

    和 ASS 的 ScaleX / Spacing 一个口径：整行居中不变，字距拉开后整体再居中一次。
    """
    center_x, width_scale, spacing = params
    left, top, width, height = rect
    center = left + width / 2.0
    offset = (index - (count - 1) / 2.0) * spacing
    new_left = center_x + width_scale * (center - center_x) + offset - width * width_scale / 2.0
    return (int(round(new_left)), top,
            max(1, int(round(width * width_scale))), height)


def compose_line(self, overlay):
    """整行花字：逐字按层拼回去（带字距/横向缩放）。

    只在行样式改了字距/横向缩放时才用这条路；默认样式仍走原来的整行渲染，
    保证已经验收过的观感不动。
    """
    import cv2
    import numpy as np

    style = self.factory.style_of(overlay)
    if style is None:
        return None
    font_file = self.factory.font_file_of(getattr(overlay, "font", "") or style.font)
    if font_file is None:
        return None
    geometry = self._geometry_of(overlay, font_file)
    sprites = self.sprites(overlay)
    if geometry is None or not sprites or all(sprite is None for sprite in sprites):
        return None
    _, line_box, _ = geometry
    params = layout_params(overlay, line_box)
    count = len(overlay.text)
    canvas = np.zeros((overlay.canvas_h, overlay.canvas_w, 4), np.float32)
    layer_count = max(len(sprite.layers) for sprite in sprites if sprite is not None)
    for layer_index in range(layer_count):
        for sprite in sprites:
            if sprite is None:
                continue
            source = (sprite.layers[layer_index]
                      if layer_index < len(sprite.layers) else sprite.layers[0])
            rgba = _read_rgba(source)
            if rgba is None:
                continue
            left, top, width, height = laid_out_rect(sprite.rect, sprite.index,
                                                     count, params)
            rgba = cv2.resize(rgba, (width, height), interpolation=cv2.INTER_AREA)
            _blend(canvas, rgba, left, top)
    return canvas


def _read_rgba(path):
    """读 RGBA（不能用 huazi_sdf.read_image：那个读的是灰度距离场）。"""
    import cv2
    import numpy as np

    try:
        buffer = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    image = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        return None
    return cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0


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
