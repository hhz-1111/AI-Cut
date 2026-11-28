"""三套新花字的验收脚本：参考帧 vs 应用渲染，逐层/逐色 IoU + 边界区 MAE。

参考帧从哪来（按顺序找）：
  1. `workspace/reports/huazi/exports/new/<样式 id>.png`（用户截图最省事）
  2. `workspace/reports/huazi/exports/new/<样式 id>.mp4`（取中间帧）
  3. 第一套（red3d）退到草稿封面 `draft_cover.jpg`（t=0 就是这一套）

用法：
    .venv\\Scripts\\python.exe scripts\\huazi\\verify_new_styles.py [样式 id ...]
不给参数就全跑；没有参考帧的样式会打印"缺什么"，不算失败。
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.render.models import HuaziOverlaySpec  # noqa: E402
from server.domain.subtitle import load_huazi_catalog  # noqa: E402
from server.infra.render import HuaziOverlayFactory  # noqa: E402

CONFIG = ROOT / "config/huazi_styles.json"
EXPORTS = ROOT / "workspace/reports/huazi/exports/new"
COVER = Path(r"D:\JianyingPro Drafts\11月2日 (1)\draft_cover.jpg")
TEXTURE_ROOT = ROOT / "workspace/assets/jianying_textures"
JY_FONT = Path(r"D:\JianyingPro\11.6.0.14552\Resources\Font\SystemFont\zh-hans.ttf")
CANVAS = (1920, 1080)
STYLES = {"red3d": "土酷红色立体渐变",
          "orange_crack": "橙黄渐变裂纹",
          "crack": "综艺-裂缝"}
#: 每套花字实际有意义的"可见结构层"（背景色会把不存在的层带出来，这里固定下来）
LAYER_KEYS = {"red3d": ("white", "fill", "light"),
              "orange_crack": ("black", "white", "fill"),
              "crack": ("black", "fill", "light")}


def read_image(path: Path) -> np.ndarray:
    """读图成 RGB 0~255。cv2.imread 在中文路径上会静默失败，必须走 imdecode。"""
    buffer = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit(f"读不了图片：{path}")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32)


def reference_of(style_id: str) -> np.ndarray:
    png = EXPORTS / f"{style_id}.png"
    if png.is_file():
        return read_image(png)
    video = EXPORTS / f"{style_id}.mp4"
    if video.is_file():
        return _frame_of(video)
    if style_id == "red3d" and COVER.is_file():
        return read_image(COVER)
    raise SystemExit(
        f"「{STYLES.get(style_id, style_id)}」没有参考帧。请导出后放到 "
        f"{EXPORTS}\\{style_id}.png（或 .mp4），再跑本脚本。")


def _frame_of(video: Path) -> np.ndarray:
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "frame.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-ss", "0.5", "-i", str(video), "-frames:v", "1", str(target)],
                       check=True)
        return read_image(target)


def ink_mask(image: np.ndarray) -> np.ndarray:
    """非背景像素：和边框主色差得远就算字。黑底/白底都能用。"""
    border = np.concatenate([image[0], image[-1], image[:, 0], image[:, -1]])
    background = np.median(border, axis=0)
    distance = np.linalg.norm(image - background, axis=2)
    return (distance > 45).astype(np.uint8)


def palette_of(image: np.ndarray, mask: np.ndarray, count: int = 4) -> np.ndarray:
    """参考帧文字区的主色（k-means），按出现次数从多到少。"""
    colors = image[mask > 0]
    if len(colors) < count * 50:
        return np.array([[0, 0, 0]], np.float32)
    samples = colors[:: max(len(colors) // 20000, 1)].astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 1.0)
    _, labels, centers = cv2.kmeans(samples, count, None, criteria, 3,
                                    cv2.KMEANS_PP_CENTERS)
    weights = np.bincount(labels.ravel(), minlength=count)
    order = np.argsort(-weights)
    return centers[order]


def classify(image: np.ndarray, centers: np.ndarray, radius: float = 70.0) -> list:
    distances = np.stack([np.linalg.norm(image - center, axis=2) for center in centers])
    index = distances.argmin(axis=0)
    nearest = distances.min(axis=0)
    return [((index == order) & (nearest < radius)).astype(np.uint8)
            for order in range(len(centers))]


def iou(left: np.ndarray, right: np.ndarray) -> float:
    union = int(((left > 0) | (right > 0)).sum())
    return 1.0 if union == 0 else float(((left > 0) & (right > 0)).sum()) / union


def tol_iou(left: np.ndarray, right: np.ndarray, radius: int = 1) -> float:
    kernel = np.ones((radius * 2 + 1, radius * 2 + 1), np.uint8)
    a = (left > 0).astype(np.uint8)
    b = (right > 0).astype(np.uint8)
    matched = (a & b) | (a & cv2.dilate(b, kernel)) | (b & cv2.dilate(a, kernel))
    return float(matched.sum()) / max(int((a | b).sum()), 1)


def window_of(mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.where(mask > 0)
    return (max(int(xs.min()) - 45, 0), max(int(ys.min()) - 45, 0),
            min(int(xs.max()) + 46, mask.shape[1]), min(int(ys.max()) + 46, mask.shape[0]))


def fonts_root() -> Path:
    if not JY_FONT.is_file():
        return ROOT / "assets/fonts"
    folder = Path(tempfile.mkdtemp(prefix="huazi_font_"))
    shutil.copy2(JY_FONT, folder / "SourceHanSansCN-Heavy.otf")
    return folder


def render(style_id: str, ink_height: float, tag: str) -> np.ndarray:
    """应用栅格器 → 直通 RGBA（0~1）。背景由调用方按参考帧的底色合成。"""
    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG), fonts_root(),
                                  ROOT / "workspace/cache/huazi_verify",
                                  texture_root=TEXTURE_ROOT)
    spec = HuaziOverlaySpec(id="check", style_id=tag, text="默认文本",
                            start_frame=0, end_frame=1, ink_height=ink_height,
                            x=CANVAS[0] // 2, y=CANVAS[1] // 2,
                            canvas_w=CANVAS[0], canvas_h=CANVAS[1])
    path = factory(spec)
    if path is None:
        raise SystemExit("应用栅格器画不出来：" + factory.reason())
    buffer = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)[:, :, [2, 1, 0, 3]] / 255.0


def background_of(image: np.ndarray) -> np.ndarray:
    """参考帧的底色：取边框像素的中位数（黑底/白底导出都能用）。"""
    border = np.concatenate([image[0], image[-1], image[:, 0], image[:, -1]])
    return np.median(border, axis=0)


def composite(rgba: np.ndarray, background: np.ndarray) -> np.ndarray:
    """透明图叠到参考帧的底色上（0~255）。"""
    alpha = rgba[:, :, 3:4]
    return np.clip(rgba[:, :, :3] * 255.0 * alpha + background * (1 - alpha), 0, 255)


def structure_layers(image: np.ndarray) -> dict[str, np.ndarray]:
    """结构层：黑描边/白边/彩色填充/浅色高光。

    渐变花字没法用"一种颜色=一层"来分，所以按可见结构分层（参考帧和我们的渲染用同一套规则）。
    只统计文字区域（墨迹闭运算后的范围），否则黑底会把背景算成"黑层"、白底会算成"白层"。
    """
    rgb = np.clip(image, 0, 255)
    high, low = rgb.max(axis=2), rgb.min(axis=2)
    hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)
    saturation, value = hsv[:, :, 1], hsv[:, :, 2]
    ink = ink_mask(image)
    # 只用字附近的像素：闭运算会把黑底包进"字区域"，把背景当成黑层（问过一次）。
    region = cv2.dilate(ink, np.ones((7, 7), np.uint8))
    white = ((low > 200) & (region > 0)).astype(np.uint8)
    dark = ((high < 70) & (region > 0)).astype(np.uint8)
    fill = ((saturation > 90) & (value > 60)).astype(np.uint8)
    light = ((low > 110) & (low <= 200) & (high > 190) & (saturation < 90)).astype(np.uint8)
    return {"black": dark, "white": white, "fill": fill, "light": light}


def align_offset(ours_mask: np.ndarray, ref_mask: np.ndarray,
                 window: tuple) -> tuple[int, int]:
    """用掩码做模板匹配，返回需要的平移量。

    搜索范围限制在参考窗口附近（±120px），否则匹配会跳到画面里别的笔画上，
    字高差几像素时就会跳一次、指标忽高忽低（踩过）。
    """
    x0, y0, x1, y1 = window
    pad = 20
    crop = ref_mask[max(y0 - pad, 0):y1 + pad, max(x0 - pad, 0):x1 + pad]
    margin = 120
    left, top = max(x0 - pad - margin, 0), max(y0 - pad - margin, 0)
    right = min(x1 + pad + margin, ours_mask.shape[1])
    bottom = min(y1 + pad + margin, ours_mask.shape[0])
    search = ours_mask[top:bottom, left:right].astype(np.float32)
    if search.shape[0] < crop.shape[0] or search.shape[1] < crop.shape[1]:
        return 0, 0
    result = cv2.matchTemplate(search, crop.astype(np.float32), cv2.TM_CCORR_NORMED)
    _, _, _, location = cv2.minMaxLoc(result)
    return (left + location[0] - max(x0 - pad, 0),
            top + location[1] - max(y0 - pad, 0))


def shift_image(image: np.ndarray, dx: int, dy: int) -> np.ndarray:
    matrix = np.array([[1, 0, dx], [0, 1, dy]], np.float32)
    return cv2.warpAffine(image, matrix, (image.shape[1], image.shape[0]),
                          flags=cv2.INTER_LINEAR)


def verify(style_id: str) -> dict | None:
    try:
        reference = reference_of(style_id)
    except SystemExit as exc:
        print(exc)
        return None
    background = background_of(reference)
    reference_ink = ink_mask(reference)
    window = window_of(reference_ink)
    x0, y0, x1, y1 = window
    centers = palette_of(reference, reference_ink)
    ref_masks = classify(reference, centers)
    rows = np.where(reference_ink[y0:y1, x0:x1] > 0)[0]
    ink_bbox_height = float(rows.max() - rows.min() + 1)
    ref_layers = structure_layers(reference[y0:y1, x0:x1])
    keys = LAYER_KEYS.get(style_id, tuple(ref_layers))

    def attempt(ink_height: float):
        image = composite(render(style_id, ink_height, style_id), background)
        dx, dy = align_offset(ink_mask(image), reference_ink, window)
        ours = shift_image(image, dx, dy)
        layers = structure_layers(ours[y0:y1, x0:x1])
        score = float(np.mean([tol_iou(ref_layers[key], layers[key]) for key in keys]))
        return score, ink_height, ours

    best = None
    coarse = sorted({int(round(ink_bbox_height * ratio))
                     for ratio in (0.70, 0.74, 0.78, 0.82, 0.84,
                                   0.86, 0.88, 0.90, 0.92, 0.94)})
    for height in coarse:
        candidate = attempt(float(height))
        if best is None or candidate[0] > best[0]:
            best = candidate
    center = int(round(best[1]))
    for height in range(center - 4, center + 5):
        candidate = attempt(float(height))
        if candidate[0] > best[0]:
            best = candidate
    score, ink_height, ours = best
    result = {"style": style_id, "ink_height": ink_height,
              "background": [int(round(v)) for v in background],
              "ink_tol1": round(score, 4),
              "colors": [tuple(int(round(v)) for v in center) for center in centers]}
    ref_layers = structure_layers(reference[y0:y1, x0:x1])
    our_layers = structure_layers(ours[y0:y1, x0:x1])
    for key in ref_layers:
        result[f"layer_{key}_strict"] = round(iou(ref_layers[key], our_layers[key]), 4)
        result[f"layer_{key}_tol1"] = round(tol_iou(ref_layers[key], our_layers[key]), 4)
    ref_crop = reference[y0:y1, x0:x1]
    our_crop = ours[y0:y1, x0:x1]
    result["mae_window"] = round(float(np.abs(ref_crop - our_crop).mean()), 4)
    save_compare(style_id, ref_crop, our_crop)
    (EXPORTS.parent / f"new_{style_id}_acceptance.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def save_compare(style_id: str, ref_crop: np.ndarray, our_crop: np.ndarray) -> None:
    def fit(image: np.ndarray, width: int) -> np.ndarray:
        height = max(1, round(image.shape[0] * width / image.shape[1]))
        return cv2.resize((np.clip(image / 255.0, 0, 1) * 255).astype(np.uint8), (width, height),
                          interpolation=cv2.INTER_AREA)
    pair = np.vstack([fit(ref_crop, 900), fit(our_crop, 900)])
    target = EXPORTS.parent / f"new_{style_id}_compare.png"
    cv2.imwrite(str(target), cv2.cvtColor(pair, cv2.COLOR_RGB2BGR))
    print("对比图", target)


def main(argv: list[str]) -> int:
    EXPORTS.mkdir(parents=True, exist_ok=True)
    targets = argv or list(STYLES)
    for style_id in targets:
        print("=" * 12, STYLES.get(style_id, style_id))
        result = verify(style_id)
        if result is None:
            continue
        print("  底色", result["background"], "字高", result["ink_height"],
              "边界区 MAE", result["mae_window"], "整体墨迹 1px 容差", result["ink_tol1"])
        for key in ("black", "white", "fill", "light"):
            strict = result.get(f"layer_{key}_strict")
            tol = result.get(f"layer_{key}_tol1")
            if tol is None:
                continue
            print(f"  层 {key:6s} 严格 {strict:.4f} | 1px 容差 {tol:.4f}"
                  + ("  过" if tol >= 0.95 else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
