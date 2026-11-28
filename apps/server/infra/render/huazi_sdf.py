"""按剪映 `effect.frag` 的算法把花字栅格成透明图（着色器类）。

对着还原的三件事（单位换算的推导见 workspace/reports/huazi/SDF_ACCEPTANCE.md）：
  · 层的 alpha 是"距离场阈值"：`linearstep(1-scale-sm, 1-scale+sm, distance)`；
  · 层的位移是顶点位移，像素 = offset × 字号 × offset_ratio；
  · 层从后往前铺，预乘 alpha 覆盖（`ONE / ONE_MINUS_SRC_ALPHA`）。

距离场是用 ffmpeg 把字画成 4 倍大图再算距离得到的：**必须留够空白边**，
距离只会在图里算，框外没有样本会被当成无穷远，图层外扩就全被截断了。
"""

import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

SUPERSAMPLE = 4
#: 母版字号：距离场按它算一次，其它字号靠缩放（省掉反复调 ffmpeg，也允许小数）
MASTER_FONT = 200
#: 空白边 = 字号 × 这个比例。要盖得住最大外扩 + 位移 + 亚像素对齐。
MARGIN_RATIO = 0.45
#: 汉字墨迹高 / 字号，只用来给"字号迭代"一个起点
from ...domain.subtitle.metrics import INK_TO_FONT, RENDERED_INK_RATIO  # noqa: E402
#: 白色掩码比距离场零等值线窄约半个像素（抗锯齿边缘会被判成过渡色），
#: 所以要让"看起来的字高"等于字幕字高，距离场目标要抬高半个像素。
#: 0.5 是拿蓝底、黄底两张导出帧一起扫出来的（再大字形就偏大、再小偏小）。
MASK_EDGE_LOSS = 0.5


def read_image(path: Path) -> np.ndarray | None:
    """读图。**不能用 cv2.imread**：Windows 上路径带中文会静默返回 None。"""
    try:
        buffer = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    return cv2.imdecode(buffer, cv2.IMREAD_GRAYSCALE)


def write_image(path: Path, image: np.ndarray) -> bool:
    """写图。同理，cv2.imwrite 遇到中文路径会静默失败，必须先编码再落盘。"""
    ok, buffer = cv2.imencode(".png", image)
    if not ok:
        return False
    Path(path).write_bytes(buffer.tobytes())
    return True


def _draw_alpha(text: str, font_px: int, margin_px: int, font_file: Path,
                ffmpeg: str) -> np.ndarray:
    """把文字画出来，返回带空白边的灰度 alpha（0~1）。"""
    width = int(font_px * 1.2 * max(len(text), 1)) + margin_px * 2
    height = int(font_px * 2.5) + margin_px * 2
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "text.txt").write_text(text, encoding="utf-8")
        (work / "font.ttf").write_bytes(Path(font_file).read_bytes())
        subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}",
            "-frames:v", "1", "-vf",
            "drawtext=fontfile=font.ttf:textfile=text.txt:fontcolor=white:"
            f"fontsize={font_px}:x=(w-text_w)/2:y=(h-text_h)/2",
            "out.png",
        ], check=True, cwd=work)
        alpha = read_image(work / "out.png")
    if alpha is None:
        raise RuntimeError("花字：字画不出来（字体文件读不了）")
    ys, xs = np.where(alpha > 4)
    if len(ys) == 0:
        return np.zeros((16, 16), np.float32)
    y0, x0 = max(int(ys.min()) - margin_px, 0), max(int(xs.min()) - margin_px, 0)
    y1 = min(int(ys.max()) + 1 + margin_px, alpha.shape[0])
    x1 = min(int(xs.max()) + 1 + margin_px, alpha.shape[1])
    return alpha[y0:y1, x0:x1].astype(np.float32) / 255.0


def master_distance(text: str, font_file: Path, ffmpeg: str) -> np.ndarray:
    """母版距离场（单位像素，外正内负）。"""
    margin = int(round(MASTER_FONT * SUPERSAMPLE * MARGIN_RATIO))
    high = _draw_alpha(text, MASTER_FONT * SUPERSAMPLE, margin, font_file, ffmpeg)
    inside = (high > 0.5).astype(np.uint8)
    outside = cv2.distanceTransform(1 - inside, cv2.DIST_L2, 5)
    inner = cv2.distanceTransform(inside, cv2.DIST_L2, 5)
    signed = (outside - inner) / SUPERSAMPLE
    return cv2.resize(signed, (signed.shape[1] // SUPERSAMPLE, signed.shape[0] // SUPERSAMPLE),
                      interpolation=cv2.INTER_LINEAR)


def distance_at(master: np.ndarray, font_px: float) -> np.ndarray:
    """母版按字号缩放：网格和数值一起缩（距离单位是像素）。"""
    ratio = font_px / MASTER_FONT
    return cv2.resize(master, None, fx=ratio, fy=ratio,
                      interpolation=cv2.INTER_LINEAR) * ratio


def ink_box(field: np.ndarray) -> tuple[int, int, int, int]:
    """墨迹外框（左, 上, 右, 下）。"""
    ys, xs = np.where(field < 0)
    if len(ys) == 0:
        return (0, 0, field.shape[1], field.shape[0])
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


def font_for_ink(master: np.ndarray, ink_height: float) -> tuple[float, np.ndarray]:
    """反推字号：让**看起来的**字高等于字幕的字墨迹高（差一次就线性修正）。

    目标要乘 `RENDERED_INK_RATIO`：花字的 `ink_height` 是 size_pct 的**名义**值，
    而 libass 真画出来比名义值高约 4%（见 metrics 里的常数注释）。不乘的话，
    同一行从普通字幕换成花字会小一圈 —— 用户报的"选花字字号变小"。
    """
    target = ink_height * RENDERED_INK_RATIO + MASK_EDGE_LOSS
    font = max(target / INK_TO_FONT, 8.0)
    field = distance_at(master, font)
    top, bottom = ink_box(field)[1], ink_box(field)[3]
    if bottom > top:
        font *= target / (bottom - top)
        field = distance_at(master, font)
    return font, field


def shift(field: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """按像素位移采样：内容整体右移 dx、下移 dy。"""
    matrix = np.array([[1, 0, dx], [0, 1, dy]], np.float32)
    return cv2.warpAffine(field, matrix, (field.shape[1], field.shape[0]),
                          flags=cv2.INTER_LINEAR, borderValue=1e4)


def coverage(distance: np.ndarray, scale: float, smoothing: float) -> np.ndarray:
    """一层的覆盖率：距离场在 1-scale 处过渡，过渡宽度 2×smoothing。"""
    low = 1.0 - scale - smoothing
    return np.clip((distance - low) / (2.0 * smoothing), 0.0, 1.0)


def _rgb(color: str) -> np.ndarray:
    text = color.lstrip("#")
    return np.array([int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], np.float32)


def line_uv(field: np.ndarray):
    """整行归一化坐标（没有可切分的字框时兜底用）。"""
    left, top, right, bottom = ink_box(field)
    ys, xs = np.mgrid[0:field.shape[0], 0:field.shape[1]].astype(np.float32)
    return (np.clip((xs - left) / max(right - left, 1), 0, 1),
            np.clip((ys - top) / max(bottom - top, 1), 0, 1))


def compose(field: np.ndarray, style, font_px: float,
            texture_root: Path | None = None,
            uv_grad=None, uv_tex=None, texture_offsets=None) -> np.ndarray:
    """逐层合成（渐变/多描边/贴图/内阴影都在 `huazi_stages` 里）。"""
    from . import huazi_stages

    return huazi_stages.compose(field, style, font_px, texture_root,
                                uv_grad=uv_grad, uv_tex=uv_tex,
                                texture_offsets=texture_offsets)


def to_straight(premultiplied: np.ndarray) -> np.ndarray:
    """预乘 → 直通 alpha（PNG 要直通的，否则叠到画面上会发暗）。"""
    alpha = premultiplied[:, :, 3:4]
    safe = np.where(alpha > 1e-4, alpha, 1.0)
    return np.dstack([np.clip(premultiplied[:, :, :3] / safe, 0, 1), alpha])


def line_boxes(master: np.ndarray, ink_height: float, center: tuple[int, int],
               canvas: tuple[int, int]):
    """整行渲染的几何：每个字的字形框 + 整行墨迹框（都是画布坐标）。

    逐字栅格要用它：每个字单独画时，渐变/贴图坐标得按它在整行里的位置算，
    否则和整行渲染对不上（裂纹、渐变都会错位）。
    """
    from . import huazi_stages

    font_px, field = font_for_ink(master, ink_height)
    left, top, right, bottom = ink_box(field)
    x0 = int(round(center[0] - (left + right) / 2.0))
    y0 = int(round(center[1] - (top + bottom) / 2.0))
    boxes = [(gl + x0, gt + y0, gr + x0, gb + y0)
             for gl, gt, gr, gb in huazi_stages.glyph_boxes(field)]
    line = (left + x0, top + y0, right + x0, bottom + y0)
    return boxes, line, font_px


def window_uv(shape: tuple[int, int], window: dict):
    """按"整行里的全局坐标"造渐变/贴图坐标（逐字栅格用）。

    `window` = {"origin": 小画布左上角在整行画布里的坐标,
                "line": 整行墨迹框, "glyph": 这个字的字形框}。
    渐变按字归一化（含引擎的字形框跨度），贴图按整行归一化。
    """
    rows, cols = shape
    ys, xs = np.mgrid[0:rows, 0:cols].astype(np.float32)
    origin_x, origin_y = window["origin"]
    global_x, global_y = xs + origin_x, ys + origin_y
    left, top, right, bottom = window["line"]
    texture = (np.clip((global_x - left) / max(right - left, 1), 0, 1),
               np.clip((global_y - top) / max(bottom - top, 1), 0, 1))
    glyph_left, glyph_top, glyph_right, glyph_bottom = window["glyph"]
    style = window["style"]
    grad_u = np.clip((global_x - glyph_left) / max(glyph_right - glyph_left, 1), 0, 1)
    local_v = np.clip((global_y - glyph_top) / max(glyph_bottom - glyph_top, 1), 0, 1)
    grad_v = style.gradient_offset + style.gradient_span * local_v
    return (grad_u, grad_v), texture


def render_layers(master: np.ndarray, style, ink_height: float,
                  center: tuple[int, int], canvas: tuple[int, int],
                  texture_root: Path | None = None,
                  window: dict | None = None,
                  texture_offsets: tuple[tuple[float, float], ...] | None = None,
                  font_px: float | None = None) -> list[np.ndarray]:
    """和 `render` 一样，但**每层单独返回**一张 RGBA（直通 alpha，按层序）。

    逐字动画要按层合成才能和整行渲染一致：整行是"所有字的第 1 层、所有字的第 2 层…"，
    按字叠会把后一个字的阴影盖到前一个字的填充上。
    """
    from . import huazi_stages

    if font_px is None:
        font_px, field = font_for_ink(master, ink_height)
    else:
        field = distance_at(master, font_px)
    uvs: dict = {}
    if window is not None:
        grad, texture = window_uv(field.shape, dict(window, style=style))
        uvs = {"uv_grad": grad, "uv_tex": texture}
    layers = huazi_stages.compose_layers(field, style, font_px, texture_root,
                                         texture_offsets=texture_offsets, **uvs)
    left, top, right, bottom = ink_box(field)
    ink_cx, ink_cy = (left + right) / 2.0, (top + bottom) / 2.0
    x0 = int(round(center[0] - ink_cx))
    y0 = int(round(center[1] - ink_cy))
    images: list[np.ndarray] = []
    for premult, cover in layers:
        straight = to_straight(np.dstack([premult, np.clip(cover, 0, 1)]))
        out = np.zeros((canvas[1], canvas[0], 4), np.float32)
        _paste(out, straight, x0, y0)
        images.append(out)
    return images


def render(master: np.ndarray, style, ink_height: float, center: tuple[int, int],
           canvas: tuple[int, int], texture_root: Path | None = None,
           window: dict | None = None,
           texture_offsets: tuple[tuple[float, float], ...] | None = None,
           font_px: float | None = None) -> np.ndarray:
    """样式 + 母版距离场 → 整画布 RGBA（0~1，直通 alpha）。

    `center` 是这一行字幕的中心（画布像素）；贴的是**墨迹中心**，
    所以距离场留的空白边多宽都不影响位置。

    `window` 非空时按"整行里的全局坐标"算渐变/贴图（逐字栅格用，见 `window_uv`）。
    `font_px` 给定时直接用这个字号（逐字栅格必须传**整行算出来的字号**，
    否则每个字各自按字高反推字号，字宽/边缘和整行渲染对不上，叠起来会毛边）。
    """
    if font_px is None:
        font_px, field = font_for_ink(master, ink_height)
    else:
        field = distance_at(master, font_px)
    if window is None:
        straight = to_straight(compose(field, style, font_px, texture_root,
                                       texture_offsets=texture_offsets))
    else:
        geometry = dict(window, style=style)
        grad, texture = window_uv(field.shape, geometry)
        straight = to_straight(compose(field, style, font_px, texture_root,
                                       uv_grad=grad, uv_tex=texture,
                                       texture_offsets=texture_offsets))
    left, top, right, bottom = ink_box(field)
    ink_cx, ink_cy = (left + right) / 2.0, (top + bottom) / 2.0
    out = np.zeros((canvas[1], canvas[0], 4), np.float32)
    x0 = int(round(center[0] - ink_cx))
    y0 = int(round(center[1] - ink_cy))
    _paste(out, straight, x0, y0)
    return out


def _paste(target: np.ndarray, source: np.ndarray, left: int, top: int) -> None:
    """把 source 贴进 target（越界部分裁掉）。"""
    height, width = source.shape[:2]
    src_left, src_top = max(-left, 0), max(-top, 0)
    dst_left, dst_top = max(left, 0), max(top, 0)
    rows = min(height - src_top, target.shape[0] - dst_top)
    cols = min(width - src_left, target.shape[1] - dst_left)
    if rows <= 0 or cols <= 0:
        return
    target[dst_top:dst_top + rows, dst_left:dst_left + cols] = \
        source[src_top:src_top + rows, src_left:src_left + cols]
