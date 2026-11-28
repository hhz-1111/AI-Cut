"""01031 参考片物化：抽帧、找定格点、提取"参考文字层"、读绿幕粒子片。

为什么单独成文件：参考片是外部真值，量它的方式（抽帧口径、定格阈值、文字层
怎么取）必须能单独复现和单独质疑，不和"我们怎么渲染"搅在一起。
"""

import json
import os
import subprocess
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from golden_01031_metrics import ink_box

#: 参考片默认位置。只是"方便本机"的默认值：换片子用脚本参数 `--ref` / `--green`
#: 或同名环境变量，别改代码。
DEFAULT_REF_VIDEO = os.environ.get("CUT_GOLDEN_REF_VIDEO",
                                   r"D:\外快\01031\金粉黑底白字.mp4")
DEFAULT_GREEN_VIDEO = os.environ.get("CUT_GOLDEN_GREEN_VIDEO",
                                     r"D:\外快\01031\金粉纯绿.mp4")

#: 判"这一帧没动"的阈值（相邻帧平均绝对差，0~1 尺度）。实测：动画段每步
#: ≥0.00033（最慢的是首帧 0→1），定格段 ≤0.000002（只有 H.264 噪点），差 100 倍以上，
#: 1e-4 落在中间很稳。
HOLD_EPS = 1e-4


def ffmpeg_path() -> str:
    """ffmpeg 位置：先用环境变量，再交给项目自己的查找逻辑。"""
    override = os.environ.get("CUT_FFMPEG")
    if override:
        return override
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps"))
    from server.infra.media import find_ffmpeg

    return str(find_ffmpeg())


def ffprobe_path() -> str:
    return str(Path(ffmpeg_path()).with_name("ffprobe.exe"))


def probe(video: Path) -> dict:
    """片子的硬规格（宽高/帧率/帧数）。时间映射和画布都从这里来，不靠猜。"""
    command = [ffprobe_path(), "-v", "error", "-select_streams", "v:0",
               "-show_entries", "stream=width,height,r_frame_rate,nb_frames",
               "-of", "json", str(video)]
    info = json.loads(subprocess.run(command, capture_output=True, check=True).stdout)
    stream = info["streams"][0]
    numerator, denominator = stream["r_frame_rate"].split("/")
    return {"width": int(stream["width"]), "height": int(stream["height"]),
            "fps": Fraction(int(numerator), int(denominator)),
            "frame_count": int(stream.get("nb_frames") or 0)}


def extract(video: Path, out_dir: Path, limit: int | None = None) -> list[Path]:
    """按帧号原样抽 PNG（不重采样、不丢帧），文件名 f_000.png 起。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("f_*.png"):  # 重跑时先清掉旧帧，免得帧数对不上
        stale.unlink()
    command = [ffmpeg_path(), "-y", "-loglevel", "error", "-i", str(video),
               "-fps_mode", "passthrough", "-start_number", "0"]
    if limit:
        command += ["-frames:v", str(limit)]
    command.append(str(out_dir / "f_%03d.png"))
    subprocess.run(command, check=True)
    return sorted(out_dir.glob("f_*.png"))


def read_frame(path: Path) -> np.ndarray:
    """读一帧成 0~1 浮点 RGB。中文路径不能用 cv2.imread（会返回 None）。"""
    buffer = np.fromfile(str(path), np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"参考帧读不出来：{path}")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0


def read_rgba(path: Path) -> np.ndarray:
    """读我们落盘的 RGBA 帧（直通 alpha，0~1 浮点）。"""
    buffer = np.fromfile(str(path), np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        raise RuntimeError(f"RGBA 帧读不出来：{path}")
    return cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0


def write_rgb(path: Path, rgb: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (np.clip(rgb, 0.0, 1.0) * 255).astype(np.uint8)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(data, cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError(f"参考帧写不出来：{path}")
    path.write_bytes(buffer.tobytes())


def write_rgba(path: Path, rgba: np.ndarray) -> None:
    """写带 alpha 的 PNG。中文路径同样不能用 cv2.imwrite。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (np.clip(rgba, 0.0, 1.0) * 255).astype(np.uint8)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(data, cv2.COLOR_RGBA2BGRA))
    if not ok:
        raise RuntimeError(f"RGBA 帧写不出来：{path}")
    path.write_bytes(buffer.tobytes())


def write_image(path: Path, rgb_uint8: np.ndarray) -> None:
    """写已经是 uint8 的 RGB 图（联系表就是这张）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buffer = cv2.imencode(".png", cv2.cvtColor(rgb_uint8, cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError(f"图片写不出来：{path}")
    path.write_bytes(buffer.tobytes())


def hold_start(paths: list[Path]) -> int:
    """最后一帧"还在动"的帧号；它之后都是定格（参考片是 45，46..89 全是同一张）。

    逐帧读完就丢，不把 90 张 1080p 全留内存（那样光参考片就 2GB）。
    """
    moved, previous = 0, None
    for index, path in enumerate(paths):
        current = read_frame(path)
        if previous is not None:
            if np.abs(current - previous).mean() >= HOLD_EPS:
                moved = index
        previous = current
    return moved


def hold_text_layer(paths: list[Path], start: int) -> np.ndarray:
    """定格段的均值当"参考文字层"（直通 alpha，白色）。

    为什么取定格段：那时候动画已经结束、辉光归零（`PEDG` 曲线到 1.0 就是 0），
    画面上只剩白字，等于免费拿到一张不带任何特效的文字真值。多帧平均还能压掉
    H.264 噪点。
    """
    total = None
    for path in paths[start:]:
        gray_frame = read_frame(path).mean(axis=2)
        total = gray_frame if total is None else total + gray_frame
    if total is None:
        raise RuntimeError("参考片没有任何定格帧，取不出文字层")
    gray = total / (len(paths) - start)
    alpha = np.clip(gray, 0.0, 1.0)
    return np.dstack([np.ones_like(alpha)] * 3 + [alpha])


def load_reference(video: Path, out_dir: Path) -> dict:
    """把参考片变成可复用的数据：逐帧 PNG、定格点、参考文字层、文字框。"""
    spec = probe(video)
    paths = extract(video, out_dir)
    if len(paths) != spec["frame_count"] and spec["frame_count"]:
        raise RuntimeError(f"抽帧数不对：{len(paths)} != {spec['frame_count']}")
    hold = hold_start(paths)
    text = hold_text_layer(paths, hold)
    return {
        "video": str(video), "canvas": (spec["width"], spec["height"]),
        "fps": spec["fps"], "paths": paths, "frame_count": len(paths),
        "hold_start": hold, "animation_frames": hold + 1,
        "text": text, "box": ink_box(text[:, :, 3], 0.5),
    }


def load_green(video: Path, work_dir: Path) -> dict:
    """绿幕粒子片：同规格、只有粒子层。用来单独验粒子几何和时间映射。"""
    spec = probe(video)
    paths = extract(video, work_dir)
    return {"video": str(video), "canvas": (spec["width"], spec["height"]),
            "fps": spec["fps"], "paths": paths,
            "hold_start": hold_start(paths)}
