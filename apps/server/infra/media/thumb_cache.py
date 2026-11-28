"""缩略图缓存：按「素材 id + 内容哈希 + mtime + size + 抽帧参数」落盘。

为什么 key 里要内容哈希：素材被移走后，同路径又传了一条同名新视频时，
光看 asset_id 会命中旧图；光看 mtime/size 也怕极端情况下撞上。加上内容哈希，
换内容必然换 key，服务端不会再把旧首帧当新素材的封面。

浏览器端另外用 `?v=<content_hash>` 做 URL 版本（见前端 `mediaThumbUrl`）。

两件容易踩的并发事：
  · 同一次进编辑器会并发打同一帧很多次（胶片 30~80 格）。同一 target 已有请求在抽，
    后来的直接等那份结果，不要各起一个 ffmpeg（HDD 上这就是灾难）。
  · ffmpeg 直写 target 时，并发读会读到半张图。所以先写临时文件、成功再原子 rename。
"""

import subprocess
import threading
import uuid
from concurrent.futures import Future
from pathlib import Path
from ..project.cache_fs import cache_key

from . import find_ffmpeg
from .preview_proxy import PROFILE_540P, proxy_path

#: 缩略图每次打开都让浏览器回源校验（URL 里还有 ?v=，正常情况不会重复抽帧）；
#: 304 由路由层按 ETag/Last-Modified 判，命中就不回图。
NO_CACHE = {"Cache-Control": "private, max-age=0, must-revalidate"}

#: 按 target 路径分 in-flight：只有「同一张图」才复用，不同帧/不同素材不互相排队。
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT: dict[str, Future] = {}


def thumb_path(workspace, source, asset_id: str, seek_sec: float, width: int,
               content_hash: str = "") -> Path:
    stat = Path(source).stat()
    key = "|".join([
        str(asset_id), str(content_hash), str(stat.st_mtime_ns), str(stat.st_size),
        f"{seek_sec:.3f}", str(width),
    ])
    digest = cache_key(key, digest_len=40)
    folder = Path(workspace) / "thumbs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{digest}.jpg"


def thumb_source(workspace, source, codec: str,
                 source_height: int | None = None) -> Path:
    """抽图用哪个文件：540p 代理在就用它（小文件解码快），不在回退原片。

    只看「已存在」的代理，不在缩略图请求里触发转码——转码比抽帧贵得多，
    让项目打开时的预热去干那件事。
    """
    source = Path(source)
    try:
        proxy = proxy_path(workspace, source, codec, PROFILE_540P, source_height)
    except (OSError, ValueError):
        return source
    try:
        return proxy if proxy.is_file() and proxy.stat().st_size > 0 else source
    except OSError:
        return source


def ensure_thumb(source, target: Path, seek_sec: float, width: int) -> None:
    """没有就抽一帧写过去；抽不出来抛 RuntimeError，由路由翻成人话。

    并发调用同一 target 只有一个真正抽帧，其它等它的结果（失败也一起抛）。
    """
    if target.is_file():
        return
    key = str(target)
    with _INFLIGHT_LOCK:
        future = _INFLIGHT.get(key)
        owner = future is None
        if owner:
            future = Future()
            _INFLIGHT[key] = future
    if not owner:
        future.result()
        return
    try:
        _generate(source, target, seek_sec, width)
        future.set_result(None)
    except BaseException as exc:  # noqa: BLE001 —— 异常要转给等在同一张图上的请求
        future.set_exception(exc)
        raise
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT.pop(key, None)


def _generate(source, target: Path, seek_sec: float, width: int) -> None:
    """抽到临时文件再原子 rename：并发读到的永远是完整 jpg。"""
    temp = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.tmp.jpg")
    try:
        try:
            _extract_frame(source, temp, seek_sec, width)
        except RuntimeError:
            # 头一次 seek 就失败（素材比 1 秒还短 / 时间点正好在片尾之后）：退回第 0 帧
            _extract_frame(source, temp, 0.0, width)
        if not temp.is_file():
            # ffmpeg 退出码 0 但没出图（时间点没画面）：也退回第 0 帧再试一次
            _extract_frame(source, temp, 0.0, width)
        if not temp.is_file():
            raise RuntimeError("抽不出缩略图：这个时间点没有画面")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def _extract_frame(source, temp: Path, seek_sec: float, width: int) -> None:
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-ss", f"{seek_sec:.3f}", "-i", str(source), "-frames:v", "1",
               "-vf", f"scale={width}:-2", "-q:v", "3", str(temp)]
    try:
        subprocess.run(command, check=True, capture_output=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        temp.unlink(missing_ok=True)
        raise RuntimeError(f"抽不出缩略图：{exc}") from exc
