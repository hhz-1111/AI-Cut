"""批量缩略图拼图（sprite）：一次请求拿一整条胶片的帧。

为什么单独一个端点：胶片现在一格一个 `/thumb`，首屏 30~80 个请求，浏览器排在
6 条连接上，服务端还要起同样多个 ffmpeg。这里一次 ffmpeg 把 N 帧拼成一张图，
前端一张图按 CSS 等分显示 —— 请求数从 N 变成 1，缩放也只是换显示宽度。

复用现有缩略图链路的几样东西（别另写一套解码）：
  · `find_ffmpeg()` 和"参数错了就说人话"的报错口径；
  · `thumb_cache.thumb_path/ensure_thumb` 逐格缓存（拼图失败时的兜底路径走它，
    顺便把单格缓存也热起来，之后单张缩略图直接命中）；
  · `cache_fs.cache_key` 的缓存 key 规则 + 同目录临时文件再原子替换。
拼不出来（编码奇怪/时间点抽不到帧）时退回"逐格 ensure_thumb 再拼"，
单格失败画深灰块、索引写进响应头，不让整批失败。
"""

import json
import os
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response

from ..infra.media import find_ffmpeg
from ..infra.media.thumb_cache import NO_CACHE, ensure_thumb, thumb_path
from ..infra.project.cache_fs import cache_key
from .library_pages import find_entry

router = APIRouter()

SPRITE_DIRNAME = "sprites"
#: 拼图算法版本：改动取帧/拼图方式就 +1，旧拼图自动换 key。
SPRITE_VERSION = "1"
#: 一次最多拼多少格（胶片上限是 80 格，这里跟它对齐）。
SPRITE_MAX_TILES = 80
SPRITE_WIDTH_MIN = 32
SPRITE_WIDTH_MAX = 320
SPRITE_HEIGHT_MIN = 18
SPRITE_HEIGHT_MAX = 320
#: 整张图的像素上限：80 格 × 320×320 已经 819 万，超过就不拼（浏览器也吃不下）。
SPRITE_MAX_PIXELS = 8_000_000
#: 兜底路径并发出几路抽帧：和浏览器 6 连接差不多，再高 ffmpeg 互相抢 IO。
SPRITE_FALLBACK_WORKERS = 4
#: 抽不出来的格子画这个颜色（和胶片底色接近，不刺眼）。
PLACEHOLDER_RGB = (24, 24, 24)


@router.get("/media/{asset_id:path}/sprite", tags=["media"])
def media_sprite(request: Request, asset_id: str,
                 count: int | None = Query(default=None, ge=1,
                                           le=SPRITE_MAX_TILES),
                 times: str | None = Query(default=None),
                 from_sec: float = Query(default=0.0, ge=0),
                 to_sec: float | None = Query(default=None),
                 width: int = Query(default=96, ge=SPRITE_WIDTH_MIN,
                                    le=SPRITE_WIDTH_MAX),
                 height: int = Query(default=54, ge=SPRITE_HEIGHT_MIN,
                                     le=SPRITE_HEIGHT_MAX)) -> Response:
    """把一条素材的若干帧拼成一张横图（一格 width×height）。

    两种取帧方式二选一：
      · `count` + `from_sec`/`to_sec`：在区间里等距取 count 帧（胶片用这个）；
      · `times=0.5,2.1,...`：指定时间点（补图/调试用，走逐格缓存兜底）。
    返回头：`X-Sprite-Tiles` 格数、`X-Sprite-Mode` single-pass/composite、
    `X-Sprite-Missing` 抽不出来的格下标（逗号分隔，没有这个头 = 全成功）。
    """
    state = request.app.state
    entry = find_entry(state, asset_id)
    info = state.media_index.info_of(entry)
    if info is None:
        raise HTTPException(status_code=422, detail="读不出这条视频的信息，文件可能坏了")
    samples = _samples(count, times, from_sec, to_sec,
                       float(info.get("duration_sec") or 0.0))
    _check_pixels(width, height, len(samples))
    stem = _sprite_stem(entry, info, samples, width, height)
    target = Path(state.config.workspace_dir) / SPRITE_DIRNAME / f"{stem}.jpg"
    if target.is_file():
        return _file_response(target, len(samples))
    # 指定时间点（times=）走逐格缓存，保证抽的就是那几个点；等距 count 才用一次 tile。
    allow_one_pass = times is None and len(samples) > 1
    mode, missing = _build(state, entry, info, samples, width, height, target,
                           allow_one_pass)
    if mode == "":
        raise HTTPException(status_code=422, detail="拼不出缩略图，视频文件可能损坏")
    return _content_response(target, len(samples), missing, mode)


def _samples(count, times, from_sec: float, to_sec: float | None,
             duration: float) -> list[float]:
    """把请求参数翻成按顺序的取帧时间点；参数不对就 422 说人话。"""
    if times is not None and count is not None:
        raise HTTPException(status_code=422, detail="count 和 times 只能给一个")
    if times is not None:
        return _parse_times(times)
    if count is None:
        raise HTTPException(status_code=422, detail="要 count 或 times 其中一个")
    start = max(0.0, float(from_sec))
    end = float(to_sec) if to_sec is not None else duration
    if duration > 0:
        end = min(end, duration)
    if end <= start:
        raise HTTPException(status_code=422,
                            detail=f"时间范围不对：{start:g} → {end:g} 秒")
    span = end - start
    return [start + (index + 0.5) * span / count for index in range(count)]


def _parse_times(times: str) -> list[float]:
    """`0.5,2.1` → [0.5, 2.1]；空列表/坏数字都 422，别静默拼出空图。"""
    values: list[float] = []
    for part in str(times).split(","):
        text = part.strip()
        if not text:
            continue
        try:
            values.append(float(text))
        except ValueError as exc:
            raise HTTPException(status_code=422,
                                detail=f"时间点看不懂：{text!r}") from exc
    if not values:
        raise HTTPException(status_code=422, detail="times 不能为空列表")
    return values


def _check_pixels(width: int, height: int, count: int) -> None:
    if count <= 0:
        raise HTTPException(status_code=422, detail="至少要一格")
    if width * height * count > SPRITE_MAX_PIXELS:
        raise HTTPException(
            status_code=422,
            detail=f"拼图太大（{count} 格 × {width}×{height}），减少格数或缩小尺寸")


def _sprite_stem(entry, info: dict, samples: list[float], width: int,
                 height: int) -> str:
    """拼图缓存 key：素材内容 + 取帧参数 + 算法版本，任一变就重拼。"""
    stat = Path(entry.path).stat()
    return cache_key(
        entry.asset_id, str(info.get("content_hash", "")), stat.st_mtime_ns,
        stat.st_size, f"{width}x{height}", "|".join(f"{item:.3f}" for item in samples),
        SPRITE_VERSION, digest_len=40)


def _build(state, entry, info: dict, samples: list[float], width: int,
           height: int, target: Path, allow_one_pass: bool) -> tuple[str, list[int]]:
    """先试一次 ffmpeg 出整张；不行再逐格兜底。返回 (模式, 缺的格下标)。"""
    if allow_one_pass:
        target.parent.mkdir(parents=True, exist_ok=True)
        # 临时文件也要以 .jpg 结尾：ffmpeg 按扩展名猜容器，.tmp 结尾会直接报错。
        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp.jpg")
        try:
            if _one_pass(entry.path, temp, samples, width, height):
                os.replace(temp, target)
                _write_sidecar(target, [], "single-pass")
                return "single-pass", []
        finally:
            temp.unlink(missing_ok=True)
    data, missing = _composite(state, entry, info, samples, width, height)
    if data is None:
        return "", []
    _write_atomic(target, data)
    _write_sidecar(target, missing, "composite")
    return "composite", missing


def _one_pass(source, target: Path, samples: list[float], width: int,
              height: int) -> bool:
    """一次 ffmpeg：抽的正好是 samples 这几个时间点（tile 成一行）。失败交给兜底。"""
    start = samples[0]
    step = (samples[-1] - samples[0]) / (len(samples) - 1)
    if step <= 0:
        return False
    # 从第一个采样点 seek、按 1/step 出帧：第 k 帧正好落在 samples[k]。
    fps = 1.0 / step
    span = step * len(samples)
    filters = (f"fps={fps:.6f},"
               f"scale={width}:{height}:force_original_aspect_ratio=increase,"
               f"crop={width}:{height},tile={len(samples)}x1")
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-ss", f"{start:.3f}", "-t", f"{span:.3f}", "-i", str(source),
               "-vf", filters, "-frames:v", "1", "-q:v", "3", str(target)]
    try:
        subprocess.run(command, check=True, capture_output=True)
    except (subprocess.CalledProcessError, OSError):
        target.unlink(missing_ok=True)
        return False
    return target.is_file()


def _composite(state, entry, info: dict, samples: list[float], width: int,
               height: int) -> tuple[bytes | None, list[int]]:
    """逐格 `ensure_thumb`（复用单张缓存）再拼一行；单格失败画灰块。"""
    workspace = state.config.workspace_dir
    digest = str(info.get("content_hash", ""))
    with ThreadPoolExecutor(max_workers=SPRITE_FALLBACK_WORKERS) as pool:
        tiles = list(pool.map(
            lambda item: _load_tile(workspace, entry, digest, item, width, height),
            samples))
    missing = [index for index, tile in enumerate(tiles) if tile is None]
    placeholder = np.full((height, width, 3), PLACEHOLDER_RGB, dtype=np.uint8)
    canvas = np.hstack([placeholder if tile is None else tile for tile in tiles])
    ok, encoded = cv2.imencode(".jpg", canvas,
                               [int(cv2.IMWRITE_JPEG_QUALITY), 82])
    return (encoded.tobytes() if ok else None), missing


def _load_tile(workspace, entry, content_hash: str, t_sec: float,
               width: int, height: int):
    """一格：走单张缩略图缓存（同一条缓存以后单张请求直接命中），再裁成 width×height。"""
    seek = round(max(0.0, float(t_sec)), 3)
    target = thumb_path(workspace, entry.path, entry.asset_id, seek, width,
                        content_hash)
    try:
        ensure_thumb(entry.path, target, seek, width)
        image = cv2.imdecode(np.fromfile(str(target), dtype=np.uint8),
                             cv2.IMREAD_COLOR)
    except (RuntimeError, OSError, ValueError, cv2.error):
        return None
    return _cover_crop(image, width, height) if image is not None else None


def _cover_crop(image, width: int, height: int):
    """等比放大到盖住 width×height，再居中等比裁掉多余（和前端 object-fit:cover 一致）。"""
    src_h, src_w = image.shape[:2]
    scale = max(width / max(src_w, 1), height / max(src_h, 1))
    resized = cv2.resize(image, (max(1, round(src_w * scale)),
                                 max(1, round(src_h * scale))),
                         interpolation=cv2.INTER_AREA)
    top = max(0, (resized.shape[0] - height) // 2)
    left = max(0, (resized.shape[1] - width) // 2)
    return resized[top:top + height, left:left + width]


def _write_atomic(target: Path, data: bytes) -> None:
    """同目录临时文件再原子替换：并发请求不会读到写了一半的图。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _file_response(target: Path, count: int) -> FileResponse:
    missing, mode = _read_sidecar(target)
    return FileResponse(target, media_type="image/jpeg",
                        headers=_headers(count, missing, mode))


def _read_sidecar(target: Path) -> tuple[list[int], str]:
    """缓存命中时从旁注拿"哪些格是灰块/当初怎么拼的"；坏文件就当全成功。"""
    try:
        payload = json.loads(target.with_suffix(".json").read_text(encoding="utf-8"))
        missing = [int(item) for item in payload.get("missing") or []]
        mode = str(payload.get("mode") or "cached")
        return missing, mode
    except (OSError, ValueError, TypeError, AttributeError):
        return [], "cached"


def _write_sidecar(target: Path, missing: list[int], mode: str) -> None:
    _write_atomic(target.with_suffix(".json"),
                  json.dumps({"missing": missing, "mode": mode}).encode("utf-8"))


def _content_response(target: Path, count: int, missing: list[int],
                      mode: str) -> Response:
    return Response(content=Path(target).read_bytes(), media_type="image/jpeg",
                    headers=_headers(count, missing, mode))


def _headers(count: int, missing: list[int], mode: str) -> dict[str, str]:
    headers = {"X-Sprite-Tiles": str(count), "X-Sprite-Mode": mode}
    if missing:
        headers["X-Sprite-Missing"] = ",".join(str(item) for item in missing)
    headers.update(NO_CACHE)
    return headers
