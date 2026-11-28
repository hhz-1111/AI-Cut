"""素材索引缓存：记住每个文件的探测结果和内容哈希，别每次都 ffprobe。

素材库有 88 条素材，列表页一次 ffprobe + 全文件哈希要几十秒；按「路径 + mtime + size」
缓存到 workspace/media_index.json，命中就直接读。首次建索引慢一点可以接受，
之后打开素材库是毫秒级。

视频和音频都收：音乐库要列音频时长，也不能每次打开都重新 ffprobe 一遍。
上层靠 `has_video` 区分，不用再看后缀猜。

放 infra：它只跟磁盘和 ffprobe 打交道，不关心"这条素材该不该显示"。
"""

import threading
from pathlib import Path

from .media import LibraryEntry, ProbeError, ProbeOptions, probe
from .video.cache import load as load_cache
from .video.cache import save as save_cache
from .video.materials import content_hash

VERSION = "3"


class MediaIndex:
    def __init__(self, path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._items = load_cache(self._path, VERSION, lambda item: item)

    def info_of(self, entry: LibraryEntry) -> dict | None:
        """一条素材的探测结果；文件坏了返回 None（列表跳过，不让整个接口报错）。"""
        try:
            stat = entry.path.stat()
        except OSError:
            return None

        key = str(entry.path.resolve()).lower()
        cached = self._hit(key, stat)
        if cached is not None:
            return cached

        info = _read(entry.path)
        if info is None:
            return None
        info.update({"mtime_ns": stat.st_mtime_ns, "size": stat.st_size})
        with self._lock:
            self._items[key] = info
            save_cache(self._path, VERSION, self._items)
        return info

    def versions_of(self, entries) -> dict[str, str]:
        """asset_id -> 内容哈希；给前端缩略图 URL 做缓存版本，换文件必换 URL。"""
        versions: dict[str, str] = {}
        for entry in entries:
            info = self.info_of(entry)
            digest = str((info or {}).get("content_hash", ""))
            if digest:
                versions[entry.asset_id] = digest
        return versions

    def _hit(self, key: str, stat) -> dict | None:
        with self._lock:
            cached = self._items.get(key)
        if cached is None:
            return None
        same = (cached.get("mtime_ns") == stat.st_mtime_ns
                and cached.get("size") == stat.st_size)
        return cached if same else None


def _read(path: Path) -> dict | None:
    """探一次。列表页不值得逐帧实测帧率（那要把整条片子解一遍），只读声明值。"""
    try:
        info = probe(path, ProbeOptions(verify_frame_rate=False))
    except ProbeError:
        return None
    if not info.has_video and not info.has_audio:
        return None
    if info.has_video and info.frame_count <= 0:
        return None
    try:
        digest = content_hash(path)
    except OSError:
        return None
    video = info.video
    return {
        "has_video": info.has_video,
        "width": video.width if video else 0,
        "height": video.height if video else 0,
        "codec": str((video.codec if video else info.audio.codec) or ""),
        "pix_fmt": str(video.pixel_format or "") if video else "",
        "fps": str(info.fps) if video else "",
        "frames": info.frame_count if video else 0,
        "duration_sec": round(info.duration_sec, 3),
        "has_audio": info.has_audio,
        "content_hash": digest,
    }
