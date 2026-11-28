"""anim_parity 的纯计算：SSIM/MAE/覆盖率指标、联系表、并排/闪烁/差异视频。

SSIM 按 Wang 2004 的标准定义自己实现（仓库不能加依赖）：
  · 输入转 BT.601 luma（0~1），11×11 高斯窗 σ=1.5，C1=(0.01)²、C2=(0.03)²；
  · data_range = 1（输入已归一化）。
另给「前景并集包围盒 ROI」的 SSIM 作为辅助/可见性证据（门禁仍看整帧）。
"""

from pathlib import Path
import subprocess

import cv2
import numpy as np

from golden_01031_ref import ffmpeg_path, write_image

VISIBLE = 8.0 / 255.0
GAIN = 8.0


def composed(rgba: np.ndarray) -> np.ndarray:
    """直通 alpha → 黑底合成 RGB（参考片就是这个空间）。"""
    return rgba[:, :, :3] * rgba[:, :, 3:4]


def luma(rgb: np.ndarray) -> np.ndarray:
    return (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1]
            + 0.114 * rgb[:, :, 2]).astype(np.float32)


def ssim(left: np.ndarray, right: np.ndarray) -> float:
    """灰度 SSIM（0~1）。两边都接受 RGB 或 luma 2D。"""
    x = luma(left) if left.ndim == 3 else left
    y = luma(right) if right.ndim == 3 else right
    c1, c2 = (0.01) ** 2, (0.03) ** 2
    kernel = (11, 11)
    mu_x = cv2.GaussianBlur(x, kernel, 1.5)
    mu_y = cv2.GaussianBlur(y, kernel, 1.5)
    mx2, my2, mxy = mu_x * mu_x, mu_y * mu_y, mu_x * mu_y
    sx2 = cv2.GaussianBlur(x * x, kernel, 1.5) - mx2
    sy2 = cv2.GaussianBlur(y * y, kernel, 1.5) - my2
    sxy = cv2.GaussianBlur(x * y, kernel, 1.5) - mxy
    value = ((2 * mxy + c1) * (2 * sxy + c2)) / (
        (mx2 + my2 + c1) * (sx2 + sy2 + c2))
    return float(value.mean())


def mean_abs(left: np.ndarray, right: np.ndarray, mask=None) -> float:
    diff = np.abs(left - right)
    if mask is None:
        return float(diff.mean() * 255.0)
    if not mask.any():
        return 0.0
    return float(diff[mask].mean() * 255.0)


def union_mask(ref_rgb: np.ndarray, ours_alpha: np.ndarray) -> np.ndarray:
    return (ref_rgb.max(axis=2) > VISIBLE) | (ours_alpha > VISIBLE)


def roi_box(mask: np.ndarray, pad: int = 4):
    ys, xs = np.where(mask)
    if len(ys) == 0:
        return None
    height, width = mask.shape
    return (max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad),
            min(width, int(xs.max()) + 1 + pad), min(height, int(ys.max()) + 1 + pad))


def frame_metrics(ref_rgb: np.ndarray, ours_rgba: np.ndarray) -> dict:
    """一帧：整帧 MAE/SSIM + 前景并集 MAE/IoU + ROI SSIM（辅助）。"""
    ours = composed(ours_rgba)
    mask = union_mask(ref_rgb, ours_rgba[:, :, 3])
    box = roi_box(mask)
    roi_ssim = 1.0
    if box is not None:
        x0, y0, x1, y1 = box
        roi_ssim = ssim(ref_rgb[y0:y1, x0:x1], np.clip(ours, 0, 1)[y0:y1, x0:x1])
    return {
        "mae_frame": round(mean_abs(ref_rgb, ours), 3),
        "mae_foreground": round(mean_abs(ref_rgb, ours, mask), 3),
        "ssim_frame": round(ssim(ref_rgb, np.clip(ours, 0, 1)), 6),
        "ssim_roi": round(roi_ssim, 6),
        "iou_visible": round(iou(ours_rgba[:, :, 3], ref_rgb.max(axis=2)), 4),
        "roi_box": list(box) if box else None,
        "coverage": round(float(mask.mean()), 6),
    }


def iou(left: np.ndarray, right: np.ndarray) -> float:
    a, b = left > VISIBLE, right > VISIBLE
    union = np.logical_or(a, b).sum()
    return 1.0 if not union else float(np.logical_and(a, b).sum() / union)


def effect_region_metrics(ref_rgb: np.ndarray, ours_rgba: np.ndarray,
                          text_alpha: np.ndarray, dilate: int = 13) -> dict:
    """只算「效果区」：把字形附近（dilate 后）抠掉，只看辉光/粒子/扫光。

    冰雪逐字入场没法把参考文字层当静态输入，这一栏是「效果本身」的近似证据。
    """
    glyph = (text_alpha > VISIBLE).astype(np.uint8)
    near = cv2.dilate(glyph, np.ones((dilate, dilate), np.uint8)) > 0
    mask = ~near
    ours = composed(ours_rgba)
    return {"mae_effect": round(mean_abs(ref_rgb, ours, mask), 3),
            "ssim_effect": round(ssim(ref_rgb, np.clip(ours, 0, 1)) if mask.mean() < 2e-6
                                 else ssim(_masked(ref_rgb, mask), _masked(ours, mask)), 6),
            "pixels": int(mask.sum())}


def _masked(rgb: np.ndarray, mask: np.ndarray) -> np.ndarray:
    out = rgb.copy()
    out[~mask] = 0.0
    return out


def summarize(rows: list[dict]) -> dict:
    """对一组逐帧指标求均值/最差/最差帧。"""
    if not rows:
        return {}
    def values(key):
        return [row[key] for row in rows if key in row]
    mae = values("mae_frame")
    ssims = values("ssim_frame")
    worst = min(rows, key=lambda row: row["ssim_frame"])
    return {
        "frames": len(rows),
        "mae_mean": round(float(np.mean(mae)), 3),
        "mae_max": round(float(np.max(mae)), 3),
        "ssim_mean": round(float(np.mean(ssims)), 6),
        "ssim_min": round(float(np.min(ssims)), 6),
        "roi_ssim_mean": round(float(np.mean(values("ssim_roi"))), 6),
        "roi_ssim_min": round(float(np.min(values("ssim_roi"))), 6),
        "worst_frame": int(worst.get("frame", -1)),
        "worst_progress": worst.get("progress"),
        "worst_mae": round(float(worst["mae_frame"]), 3),
    }


def diff_image(ref_rgb: np.ndarray, ours_rgba: np.ndarray,
               gain: float = GAIN) -> np.ndarray:
    delta = np.abs(ref_rgb - composed(ours_rgba)).mean(axis=2)
    return np.repeat(np.clip(delta * gain, 0.0, 1.0)[:, :, None], 3, axis=2)


def label(image: np.ndarray, text: str, origin=(8, 24)) -> np.ndarray:
    """在 uint8 RGB 图上写 ASCII 标签（cv2 不支持中文；报告里注明标签含义）。"""
    out = image.copy()
    cv2.putText(out, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2,
                cv2.LINE_AA)
    return out


def side_by_side(ours_rgb: np.ndarray, ref_rgb: np.ndarray, frame: int,
                 left_label="OURS (A full-chain)", right_label="REF (CAPCUT)") -> np.ndarray:
    height, width = ref_rgb.shape[:2]
    ours = cv2.resize(np.clip(ours_rgb, 0, 1), (width, height))
    canvas = np.concatenate([_u8(ours), _u8(ref_rgb)], axis=1)
    canvas = label(canvas, f"{left_label}  f{frame}")
    canvas = label(canvas, f"{right_label}  f{frame}", (width + 8, 24))
    return canvas


def preview_side_by_side(preview_rgb: np.ndarray, ref_rgb: np.ndarray,
                         frame: int) -> np.ndarray:
    """预览 360p 帧双线性放大到参考分辨率，和参考并排（只作观感对照）。"""
    height, width = ref_rgb.shape[:2]
    ours = cv2.resize(_u8(np.clip(preview_rgb, 0, 1)), (width, height),
                      interpolation=cv2.INTER_LINEAR)
    canvas = np.concatenate([ours, _u8(ref_rgb)], axis=1)
    canvas = label(canvas, f"PREVIEW 360p (upscaled)  f{frame}")
    canvas = label(canvas, f"REF (CAPCUT)  f{frame}", (width + 8, 24))
    return canvas


def flicker_frame(frames: list[np.ndarray], index: int, frame: int) -> np.ndarray:
    """每 10 帧在 ours / ref 之间切一次。"""
    show_ours = (index // 10) % 2 == 0
    text = "A = OURS" if show_ours else "B = REF (CAPCUT)"
    return label(_u8(frames[0] if show_ours else frames[1]),
                 f"FLICKER  {text}  f{frame}")


def diff_frame(ref_rgb: np.ndarray, ours_rgba: np.ndarray, frame: int) -> np.ndarray:
    return label(_u8(diff_image(ref_rgb, ours_rgba)),
                 f"DIFF x{int(GAIN)}  OURS vs REF (CAPCUT)  f{frame}")


class VideoWriter:
    """ffmpeg rawvideo 管道编码（RGB24 → H.264 yuv420p），不落中间文件。"""

    def __init__(self, path: Path, size: tuple[int, int], fps: int, crf: int = 20):
        self.path = path
        self.width, self.height = size
        self.proc = subprocess.Popen(
            [ffmpeg_path(), "-y", "-loglevel", "error", "-f", "rawvideo",
             "-pix_fmt", "rgb24", "-s", f"{self.width}x{self.height}",
             "-r", str(fps), "-i", "-", "-c:v", "libx264", "-crf", str(crf),
             "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)],
            stdin=subprocess.PIPE)

    def write(self, frame: np.ndarray) -> None:
        if frame.shape != (self.height, self.width, 3):
            frame = cv2.resize(frame, (self.width, self.height))
        self.proc.stdin.write(np.ascontiguousarray(frame, dtype=np.uint8).tobytes())

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait()
        if self.proc.returncode != 0:
            raise RuntimeError(f"视频编码失败：{self.path}")


def write_contact(items: list[dict], out: Path) -> None:
    """items: {frame, progress, ref, ours, diff}；一行一张，ours|ref|diff 三列。"""
    if not items:
        return
    first = items[0]["ref"]
    height, width = first.shape[:2]
    scale = min(1.0, 420.0 / width)
    cell_w, cell_h = int(width * scale), int(height * scale)
    rows = []
    for item in items:
        row = []
        for key, text in (("ours", "OURS (A)"), ("ref", "REF (CAPCUT)"),
                          ("diff", f"DIFF x{int(GAIN)}")):
            image = cv2.resize(_u8(item[key]), (cell_w, cell_h))
            row.append(label(image, f"{text}  f{item['frame']} p={item['progress']:.2f}"))
        rows.append(np.concatenate(row, axis=1))
    write_image(out, np.concatenate(rows, axis=0))


def gate(summary: dict) -> dict:
    """金粉门禁用 B（隔离字体）；冰雪没有 B，用全链路 A。"""
    anim = summary.get("anim_B") or summary["anim"]
    checks = {
        "ssim_mean_ge_090": anim["ssim_mean"] >= 0.90,
        "ssim_min_ge_080": anim["ssim_min"] >= 0.80,
        "mae_le_3": anim["mae_mean"] <= 3.0 and anim["mae_max"] <= 3.5,
    }
    return {"checks": checks, "pass": all(checks.values())}


def font_layer(ours: np.ndarray, reference: np.ndarray) -> dict:
    """字体层单独对比：同一段白字，差别只在字形/字重（不是效果算法）。"""
    return {
        "mae_alpha": round(mean_abs(ours[:, :, 3:4], reference[:, :, 3:4]), 3),
        "iou_alpha": round(iou(ours[:, :, 3], reference[:, :, 3]), 4),
        "note": "参考片字体是剪映默认字重，仓库只有 Heavy/Bold；这一栏不算效果缺陷",
    }


def write_json(path: Path, data: dict) -> None:
    import json
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _u8(rgb: np.ndarray) -> np.ndarray:
    return (np.clip(rgb, 0.0, 1.0) * 255).astype(np.uint8)
