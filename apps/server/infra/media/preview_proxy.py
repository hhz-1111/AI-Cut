"""浏览器预览代理：Chromium 解不了的编码/像素格式，先转一份 H.264 再给 <video>。

现在覆盖两类：
  · HEVC / H.265（Chromium 支持不稳定，经常只出第一帧）
  · 非 8bit 4:2:0 的 H.264（10bit、4:2:2、4:4:4 在 Chromium 里会黑屏）+ ProRes 这类
    Chromium 根本不认的编码

出片仍然用原文件（ffmpeg 能解）；这里只影响预览。缓存按「路径 + 修改时间 + 大小」失效。
缩略图也会用这里的 `proxy_path()` 判断"540p 代理在不在"——在就从代理抽帧，不在回退原片。
"""

import subprocess
import threading
import uuid
from pathlib import Path
from ..project.cache_fs import cache_key

from ..media import find_ffmpeg

#: Chromium 稳定能播的编码。不在这个名单里的一律转 H.264 代理。
SUPPORTED_CODECS = ("h264", "vp8", "vp9", "av1")

#: H.264 只有 8bit 4:2:0 在 Chromium 里稳定；10bit（yuv420p10le）、4:2:2、4:4:4 会黑屏。
SUPPORTED_H264_PIX_FMTS = ("yuv420p", "yuvj420p")

from .preview_quality import (PROFILE_1080P, PROFILE_540P, PROFILE_720P,
                              PROFILE_COMPAT, PREVIEW_HEIGHTS, PROFILES)

#: 540p/720p 的短 GOP：让 seek 不用从很远的关键帧解起（540p 实测 p95 60ms → 3ms）。
SHORT_GOP = 12
#: 1080p fallback 的上限：源高超过它才缩，否则保持源分辨率（原画质）。
MAX_FALLBACK_HEIGHT = 1920


def needs_proxy(codec: str, pixel_format: str = "") -> bool:
    name = str(codec or "").strip().lower()
    if name not in SUPPORTED_CODECS:
        return True
    pixels = str(pixel_format or "").strip().lower()
    if name == "h264" and pixels and pixels not in SUPPORTED_H264_PIX_FMTS:
        return True
    return False


#: 同一份代理可能被「预热」和「视频请求」同时要：两边各写各的临时文件会互相踩，
#: 产出能播一半、后半段解不出来的坏文件（2026-11-12 实测：540p 基底代理 9164 条
#: 解码错误，浏览器里表现为前半段没声音）。按目标路径加进程内锁，串行化同一份转换。
_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def _lock_of(target: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(str(target), threading.Lock())


def proxy_path(workspace, source: Path, codec: str,
               profile: str = PROFILE_COMPAT,
               source_height: int | None = None) -> Path:
    """按档位算代理目标路径（只算不生成）。

    缩略图用它判断「便宜的那份代理在不在」：存在就从代理抽帧，缺了回退原片；
    生成仍只走 proxy_of，别在别处顺手转码。
    """
    if profile not in PROFILES:
        raise ValueError(f"未知的预览档位：{profile}")
    return _target_of(workspace, source, codec, profile,
                      _scale_height(profile, source_height))


def proxy_of(workspace, source: Path, codec: str,
             profile: str = PROFILE_COMPAT, source_height: int | None = None) -> Path:
    """返回 H.264 预览文件路径；没有就转一份。

    profile=compat 只转浏览器解不了的（HEVC/10bit 等），保持源分辨率；
    profile=540p/720p 转该高度、短 GOP，**不放大**（源更小就保持源高）；
    profile=1080p 只给解不了的源做兼容转码：保持源分辨率，源高 >1920 才降到 1920。
    """
    scale_height = _scale_height(profile, source_height)
    target = _target_of(workspace, source, codec, profile, scale_height)
    digest = target.stem
    with _lock_of(target):
        if target.is_file() and target.stat().st_size > 0:
            return target
        temp = target.with_name(f".{digest}.{uuid.uuid4().hex}.tmp.mp4")
        command = _command_of(source, profile, scale_height, temp)
        try:
            subprocess.run(command, check=True, capture_output=True)
            temp.replace(target)
        except (subprocess.CalledProcessError, OSError) as exc:
            temp.unlink(missing_ok=True)
            raise RuntimeError(f"生成预览代理失败：{exc}") from exc
    return target


def _target_of(workspace, source: Path, codec: str, profile: str,
               scale_height: int | None) -> Path:
    folder = Path(workspace) / "cache" / "preview_proxy"
    folder.mkdir(parents=True, exist_ok=True)
    stat = source.stat()
    # 540p 常态（源高≥540）不把有效高度写进 key：旧 540p 代理缓存继续命中。
    height_tag = "" if scale_height in (None, PREVIEW_HEIGHTS.get(profile)) \
        else f"|h={scale_height}"
    key = (f"{source.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{codec}|"
           f"{profile}{height_tag}")
    digest = cache_key(key, digest_len=40)
    return folder / f"{digest}.mp4"


def _scale_height(profile: str, source_height: int | None) -> int | None:
    """这一档要缩到多高；None = 加 scale。540/720 不放大，源更小就源高。"""
    tier = PREVIEW_HEIGHTS.get(profile)
    if tier is not None:
        return min(tier, source_height) if source_height else tier
    if profile == PROFILE_1080P and source_height and source_height > MAX_FALLBACK_HEIGHT:
        return MAX_FALLBACK_HEIGHT
    return None


def _command_of(source: Path, profile: str, scale_height: int | None,
                temp: Path) -> list[str]:
    """ffmpeg 参数。540p 的命令列表是兼容性基线，改动必须同步改测试。"""
    command = [
        str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(temp),
    ]
    if scale_height is not None:
        # -2 保证宽高是偶数（H.264 要求），横竖屏都按高度缩。
        extra = ["-vf", f"scale=-2:{scale_height}"]
        if profile in PREVIEW_HEIGHTS:
            extra += ["-g", str(SHORT_GOP)]
        command[command.index("-c:a"):command.index("-c:a")] = extra
    return command
