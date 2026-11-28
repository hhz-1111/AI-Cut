"""用基准帧标定"贴图变换"（缩放/旋转）：网格搜一遍，把最好的写回样式表。

现在贴图是按整行归一化坐标采样的（引擎是按每个字的局部 UV），所以缩放/旋转
只能靠基准帧拟合——这不是剪映参数，是"近似参数"，标定值要写进文档。

用法：
    .venv\\Scripts\\python.exe scripts\\huazi\\tune_new_styles.py red3d
    .venv\\Scripts\\python\\python.exe scripts\\huazi\\tune_new_styles.py red3d --write
"""

import dataclasses
import json
import shutil
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_new_styles as check  # noqa: E402
from server.domain.render.models import HuaziOverlaySpec  # noqa: E402
from server.domain.subtitle import load_huazi_catalog  # noqa: E402
from server.infra.render import HuaziOverlayFactory  # noqa: E402

CONFIG = ROOT / "config/huazi_styles.json"
TEXTURE_ROOT = ROOT / "workspace/assets/jianying_textures"
SCALES = (0.15, 0.2, 0.25, 0.3, 0.4, 0.55, 1.0)
ROTATIONS = (0.0, -10.0, -20.0, 10.0, 20.0)


def fonts_root() -> Path:
    if not check.JY_FONT.is_file():
        return ROOT / "assets/fonts"
    folder = Path(tempfile.mkdtemp(prefix="huazi_font_"))
    shutil.copy2(check.JY_FONT, folder / "SourceHanSansCN-Heavy.otf")
    return folder


class SingleStyle:
    """把一个改过参数的样式冒充整个目录（工厂只认 get）。"""

    def __init__(self, style) -> None:
        self.style = style
        self.is_empty = False

    def get(self, _style_id):
        return self.style


def with_texture(style, scale: float, rotate: float, tag: str):
    layers = tuple(
        dataclasses.replace(layer, texture_scale=scale, texture_rotate=rotate)
        if layer.texture else layer
        for layer in style.layers)
    return dataclasses.replace(style, id=tag, layers=layers)


def render(factory, style, ink_height: float, tag: str) -> np.ndarray:
    spec = HuaziOverlaySpec(id=tag, style_id=tag, text="默认文本", start_frame=0,
                            end_frame=1, ink_height=ink_height,
                            x=check.CANVAS[0] // 2, y=check.CANVAS[1] // 2,
                            canvas_w=check.CANVAS[0], canvas_h=check.CANVAS[1])
    path = factory(spec)
    if path is None:
        raise SystemExit("栅格器画不出来：" + factory.reason())
    buffer = np.fromfile(str(path), dtype=np.uint8)
    rgba = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED).astype(np.float32) / 255.0
    return rgba[:, :, :3][:, :, ::-1] * rgba[:, :, 3:4]


def score(ours: np.ndarray, reference: np.ndarray, reference_ink: np.ndarray,
          window: tuple, centers: np.ndarray) -> dict:
    x0, y0, x1, y1 = window
    ref_masks = check.classify(reference, centers)
    aligned = check.align_by_template(ours * 255.0, reference_ink, window)
    mine = check.classify(aligned, centers)
    ink = check.tol_iou(reference_ink[y0:y1, x0:x1], check.ink_mask(aligned)[y0:y1, x0:x1])
    color = float(np.mean([check.tol_iou(ref_masks[order][y0:y1, x0:x1],
                                         mine[order][y0:y1, x0:x1])
                           for order in range(len(centers))]))
    mae = float(np.abs(reference[y0:y1, x0:x1] - aligned[y0:y1, x0:x1]).mean())
    return {"ink": round(ink, 4), "color": round(color, 4), "mae": round(mae, 3),
            "total": round(0.5 * (1 - color) + 0.5 * (1 - ink) + mae / 255.0 * 2, 4)}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    style_id = argv[0]
    reference = check.reference_of(style_id)
    reference_ink = check.ink_mask(reference)
    window = check.window_of(reference_ink)
    x0, y0, x1, y1 = window
    centers = check.palette_of(reference, reference_ink)
    rows = np.where(reference_ink[y0:y1, x0:x1] > 0)[0]
    ink_height = float(rows.max() - rows.min() + 1) - 10
    catalog = load_huazi_catalog(CONFIG)
    base = catalog.get(style_id)
    factory = HuaziOverlayFactory(None, fonts_root(), ROOT / "workspace/cache/huazi_tune",
                                  texture_root=TEXTURE_ROOT)
    results = []
    for scale in SCALES:
        for rotate in ROTATIONS:
            tag = f"{style_id}_s{scale}_r{rotate}"
            style = with_texture(base, scale, rotate, tag)
            factory.catalog = SingleStyle(style)
            ours = render(factory, style, ink_height, tag)
            results.append((score(ours, reference, reference_ink, window, centers),
                            scale, rotate))
    results.sort(key=lambda item: item[0]["total"])
    for metrics, scale, rotate in results[:8]:
        print(f"scale {scale:4.2f} rotate {rotate:6.1f} -> {metrics}")
    best = results[0]
    print("最好:", best[1], best[2], best[0])
    if "--write" in argv:
        write_config(style_id, best[1], best[2])
    return 0


def write_config(style_id: str, scale: float, rotate: float) -> None:
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    for style in data["styles"]:
        if style["id"] != style_id:
            continue
        for layer in style["sdf"]["layers"]:
            if layer.get("texture"):
                layer["texture_scale"] = round(scale, 3)
                layer["texture_rotate"] = round(rotate, 1)
    CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已写回", CONFIG, f"（texture_scale={scale}, texture_rotate={rotate}）")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
