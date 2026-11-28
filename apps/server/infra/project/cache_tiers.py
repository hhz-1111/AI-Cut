"""预览代理的档位识别：读 mp4 头的 tkhd 高度，不依赖 ffprobe。

为什么不用 ffprobe：缓存回收脚本要能在没装 ffmpeg 的机器上跑（它只删文件）。
为什么读文件头就够：预览代理都是 `-movflags +faststart` 生成的，moov 在前部；
文件名是 sha1、目录里看不出档位，只能从内容认。
"""

import struct
from pathlib import Path

from ..media.preview_quality import TIER_HEIGHT_540, TIER_HEIGHT_720

#: moov 里 tkhd 记录显示高度；读文件头 2MB 足够（代理都很小，moov 在最前面）。
HEAD_BYTES = 2 * 1024 * 1024


def mp4_tier(path: Path) -> int:
    """0 = 540p/未知；1 = 720p；2 = 1080p-fallback（保持源分辨率/兼容代理）。

    未知按 0 处理最保守：不优先删，只在超预算时按 LRU 轮到最后。
    """
    height = mp4_display_height(path)
    if height is None or height <= TIER_HEIGHT_540:
        return 0
    if height <= TIER_HEIGHT_720:
        return 1
    return 2


def mp4_display_height(path: Path) -> int | None:
    """读 mp4 的 tkhd 高度；读不出来返回 None。"""
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(HEAD_BYTES)
    except OSError:
        return None
    return _find_tkhd(data, 0, len(data))


def _find_tkhd(data: bytes, start: int, end: int) -> int | None:
    """在 [start,end) 的 box 里找 tkhd 记录的高度；只下钻 moov/trak 两层。"""
    position = start
    while position + 8 <= end:
        size = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[position + 8:position + 16])[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            return None
        if kind == b"tkhd":
            return _height_of(data[position + header:position + min(size, header + 120)])
        if kind in (b"moov", b"trak"):
            found = _find_tkhd(data, position + header, position + size)
            if found is not None:
                return found
        position += size
    return None


def _height_of(payload: bytes) -> int | None:
    # tkhd 里 width/height 是 16.16 定点；version 0 高度在偏移 80，version 1 在 92
    if len(payload) < 4:
        return None
    offset = 80 if payload[0] == 0 else 92
    if len(payload) < offset + 4:
        return None
    height = struct.unpack(">I", payload[offset:offset + 4])[0] >> 16
    return height or None
