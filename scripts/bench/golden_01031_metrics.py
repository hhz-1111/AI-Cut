"""01031 黄金帧对比的纯计算：指标、时间对齐、联系表、绿幕粒子口径。

为什么单独成文件：这里每个函数只吃 numpy 数组，不碰文件、不碰 ffmpeg、不碰
apps/server，所以入口脚本能拼装，将来写单测也能直接调。
"""

import cv2
import numpy as np

#: 前景"看得见"的阈值（1/32）。参考片是 H.264 的黑底，0 附近有编码噪点，
#: 阈值再低会把噪点算成"有画面"，IoU 就不代表轮廓了。
VISIBLE = 8.0 / 255.0

#: 绿幕参考片的底色。导出来是 (0,254,0) 不是纯 (0,255,0)，按实测值算。
GREEN_BG = np.array([0.0, 254.0 / 255.0, 0.0], np.float32)

#: 黄金帧验收线。出处：docs/UPGRADE_MASTER_PLAN_2026-11.md H7（≤2/255、IoU≥0.98）
#: + docs/GPU_EFFECTS_PLAN.md「验收」。
TOLERANCE_MAE = 2.0
TOLERANCE_IOU = 0.98


def composed_rgb(rgba: np.ndarray) -> np.ndarray:
    """直通 alpha 的 RGBA 叠到黑底上 = rgb×alpha。

    参考片就是"特效叠黑底"的合成结果，所以必须先合成到同一空间才可比。
    """
    return rgba[:, :, :3] * rgba[:, :, 3:4]


def mean_abs_rgb(left: np.ndarray, right: np.ndarray,
                 mask: np.ndarray | None = None) -> float:
    """平均绝对差（0~255）。给了 mask 就只统计 mask 内的像素。"""
    diff = np.abs(left - right)
    if mask is None:
        return float(diff.mean() * 255.0)
    if not mask.any():
        return 0.0
    return float(diff[mask].mean() * 255.0)


def ink_box(alpha: np.ndarray, threshold: float = 0.5):
    """alpha 里"实心"部分的包围盒 (x0, y0, x1, y1)，右/下开区间；空返回 None。

    对比墨迹位置/字号必须用同一个阈值，抗锯齿边不算墨迹。
    """
    ys, xs = np.where(alpha > threshold)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def alpha_iou(left: np.ndarray, right: np.ndarray) -> float:
    """两个"可见掩码"的交并比。两边的平均亮度都算足迹，不只看实心。"""
    a, b = left > VISIBLE, right > VISIBLE
    union = np.logical_or(a, b).sum()
    if not union:
        return 1.0
    return float(np.logical_and(a, b).sum() / union)


def compare_to_ref(ref_rgb: np.ndarray, ours_rgba: np.ndarray) -> dict:
    """我们的 RGBA vs 参考片 RGB。

    · mae_frame：预乘域／合成到黑底后整帧平均绝对差（主口径，观感）；
    · mae_rgb_direct：直通 RGB 直接比（旧 `effect_parity.py` 的口径，不看 alpha），
      只在前景并集上算，留作跨脚本对照——它会把半透明辉光区算成错，不能当结论；
    · mae_foreground：预乘域只算前景并集（素材段口径）；
    · iou_visible：可见 footprint 交并比（参考片没有真 alpha，用亮度当足迹）。
    """
    ours = composed_rgb(ours_rgba)
    footprint = (ref_rgb.max(axis=2) > VISIBLE) | (ours_rgba[:, :, 3] > VISIBLE)
    return {
        "mae_frame": mean_abs_rgb(ref_rgb, ours),
        "mae_rgb_direct": mean_abs_rgb(ours_rgba[:, :, :3], ref_rgb, footprint),
        "mae_foreground": mean_abs_rgb(ref_rgb, ours, footprint),
        "iou_visible": alpha_iou(ours_rgba[:, :, 3], ref_rgb.max(axis=2)),
    }


def compare_pair(left_rgba: np.ndarray, right_rgba: np.ndarray) -> dict:
    """同一实现的两套渲染（CPU vs GPU）：整帧 / 素材段 / 真 alpha 的 IoU。"""
    left, right = composed_rgb(left_rgba), composed_rgb(right_rgba)
    footprint = (left_rgba[:, :, 3] > VISIBLE) | (right_rgba[:, :, 3] > VISIBLE)
    return {
        "mae_frame": mean_abs_rgb(left, right),
        "mae_foreground": mean_abs_rgb(left, right, footprint),
        "alpha_iou": alpha_iou(left_rgba[:, :, 3], right_rgba[:, :, 3]),
    }


def downsample(rgb: np.ndarray, factor: int = 8) -> np.ndarray:
    """整块取均值降采样。时间对齐要做 46×11 次比较，不降维会慢到没法跑。"""
    height, width = rgb.shape[:2]
    height, width = height - height % factor, width - width % factor
    channels = rgb.shape[2]
    blocks = rgb[:height, :width].reshape(height // factor, factor,
                                          width // factor, factor, channels)
    return blocks.mean(axis=(1, 3))


def alignment(ref_small, ours_small, max_shift: int = 5) -> list[dict]:
    """每个参考帧最像我们的第几帧。时间映射对不对，看这张表就行（期望偏移全 0）。

    入参必须是 `downsample()` 过的小图：46 张 1080p 全留内存就 1GB 以上了。
    第一帧全黑，任何帧都能"对上"，所以开头几帧的偏移没有意义，报告里要说清。
    """
    rows = []
    for index, frame in enumerate(ref_small):
        low = max(0, index - max_shift)
        high = min(len(ours_small) - 1, index + max_shift)
        scores = [(float(np.abs(frame - ours_small[j]).mean()), j)
                  for j in range(low, high + 1)]
        best, hit = min(scores)
        rows.append({"ref": index, "best": hit, "offset": hit - index,
                     "mae": round(best, 5)})
    return rows


def diff_panel(ref_rgb: np.ndarray, ours_rgba: np.ndarray, gain: float = 4.0) -> np.ndarray:
    """差分图放大 gain 倍（默认 ×4）再裁到 0~1：黑底上小声的偏差直接看不见。"""
    delta = np.abs(ref_rgb - composed_rgb(ours_rgba)).mean(axis=2, keepdims=True)
    return np.repeat(np.clip(delta * gain, 0.0, 1.0), 3, axis=2)


def fit_width(rgb: np.ndarray, width: int) -> np.ndarray:
    """等比缩到指定宽，联系表里每格同宽才好拼。"""
    scale = width / float(rgb.shape[1])
    size = (width, max(1, round(rgb.shape[0] * scale)))
    return cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)


def contact_sheet(rows, panel_w: int = 480, gap: int = 4) -> np.ndarray:
    """rows = [[图, 图, ...], ...]（0~1 浮点 RGB），返回 uint8 联系表。"""
    lines, widths = [], []
    for panels in rows:
        cells = [fit_width(np.clip(panel, 0, 1), panel_w) for panel in panels]
        height = max(cell.shape[0] for cell in cells)
        padded = [np.pad(cell, ((0, height - cell.shape[0]), (0, 0), (0, 0)))
                  for cell in cells]
        lines.append(np.hstack([np.hstack([cell, np.full((height, gap, 3), 0.25, np.float32)])
                                for cell in padded]))
        widths.append(lines[-1].shape[1])
    target = max(widths)
    gap_row = np.full((gap, target, 3), 0.25, np.float32)
    blocks = [np.vstack([np.pad(line, ((0, 0), (0, target - line.shape[1]), (0, 0))),
                         gap_row]) for line in lines]
    return (np.clip(np.vstack(blocks), 0.0, 1.0) * 255).astype(np.uint8)


def screen_over(base_rgb: np.ndarray, premult_rgba: np.ndarray) -> np.ndarray:
    """滤色叠加 `out = src + dst*(1-src)`，和 backDraw 的 ONE_MINUS_DST_COLOR/ONE 一致。"""
    source = premult_rgba[:, :, :3]
    return source + base_rgb * (1.0 - source)


def green_compare(ref_green_rgb: np.ndarray, particle_rgba: np.ndarray) -> dict:
    """绿幕粒子层专项对比：只比 R/B 两通道。

    G 通道被绿幕（254）压死，不含粒子信息；贴合成黑底片里粒子又是滤色加的，
    所以绿幕片是唯一能把"粒子层"单独量出来的参考。
    """
    base = np.broadcast_to(GREEN_BG, ref_green_rgb.shape).astype(np.float32)
    ours = screen_over(base, particle_rgba)
    footprint = (ref_green_rgb[:, :, 0] > VISIBLE) | (particle_rgba[:, :, 0] > VISIBLE)
    if not footprint.any():
        return {"mae_rb": 0.0, "coverage": 0.0, "ref_box": None, "ours_box": None}
    channels = [0, 2]
    diff = np.abs(ours[:, :, channels] - ref_green_rgb[:, :, channels])
    return {
        "mae_rb": float(diff[footprint].mean() * 255.0),
        "coverage": float(footprint.mean()),
        "ref_box": cloud_box(ref_green_rgb),
        "ours_box": cloud_box(ours),
    }


def cloud_box(rgb: np.ndarray, threshold: float = 16.0 / 255.0):
    """粒子云的包围盒/质心（只看 R 通道）。几何对不对靠它，不靠眼睛。"""
    mask = rgb[:, :, 0] > threshold
    ys, xs = np.where(mask)
    if len(ys) == 0:
        return None
    return {"x0": int(xs.min()), "x1": int(xs.max()) + 1, "y0": int(ys.min()),
            "y1": int(ys.max()) + 1, "width": int(xs.max() + 1 - xs.min()),
            "height": int(ys.max() + 1 - ys.min()),
            "cx": round(float(xs.mean()), 1), "cy": round(float(ys.mean()), 1)}


def halo_profile(rgb: np.ndarray, ink_box, rings: int = 5, ring_px: int = 40,
                 max_red: float = 0.15) -> list:
    """字框外每 ring_px 一圈的平均亮度（0~255）。

    为什么过滤 `R<max_red`：只想要"纯辉光"的像素，金色粒子会把平均值拉高，
    那样量出来的就不是辉光半径了。
    """
    height, width = rgb.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width]
    half_w = (ink_box[2] - ink_box[0]) / 2.0
    half_h = (ink_box[3] - ink_box[1]) / 2.0
    center_x, center_y = (ink_box[0] + ink_box[2]) / 2.0, (ink_box[1] + ink_box[3]) / 2.0
    distance = np.maximum(np.abs(xx - center_x) - half_w, np.abs(yy - center_y) - half_h)
    luminance = rgb.mean(axis=2)
    profile = []
    for ring in range(rings):
        low = ring * ring_px
        mask = (distance >= low) & (distance < low + ring_px) & (rgb[:, :, 0] < max_red)
        profile.append(round(float(luminance[mask].mean() * 255.0), 1)
                       if mask.any() else None)
    return profile


def best_shift_iou(alpha: np.ndarray, mask: np.ndarray, max_shift: int = 4) -> float:
    """两个掩码在 ±max_shift 像素内最好的 IoU（字体对比用，吃掉基线/亚像素差）。"""
    left = alpha > 0.5
    best = 0.0
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            moved = np.roll(np.roll(left, dy, axis=0), dx, axis=1)
            union = np.logical_or(moved, mask).sum()
            if union:
                best = max(best, float(np.logical_and(moved, mask).sum() / union))
    return best


def summarize(records, key: str) -> dict:
    """一列数字的 均值/最大/最小；验收要按**最差帧**判，所以 max 也留着。"""
    values = [float(record[key]) for record in records if record.get(key) is not None]
    if not values:
        return {"frames": 0}
    return {"frames": len(values), "mean": round(float(np.mean(values)), 4),
            "max": round(float(np.max(values)), 4),
            "min": round(float(np.min(values)), 4)}


def gate(summary_row: dict, key: str = "mean", mae_key: str = "mae_frame") -> bool:
    """是否过 H7 的 ≤2/255 与 IoU≥0.98（整帧 MAE 按最差帧判）。"""
    mae = summary_row.get(mae_key, {}).get("max")
    iou = summary_row.get("alpha_iou", {}).get(key)
    return mae is not None and iou is not None and mae <= TOLERANCE_MAE and iou >= TOLERANCE_IOU
