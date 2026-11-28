"""把 ffprobe 探测结果接成转换器要的接口。

转换器（domain）只认 `MediaProbe` 这个窄接口：宽、高、帧数、有没有声音。
这里负责把 infra 那份详细的探测结果削成这四样 —— 顺便也就把 domain
和 ffprobe 隔开了，将来换探测工具只改这个文件。

为什么要缓存：手动精修每改一次空镜都要把每个素材探一遍帧数，而探测里的
帧时间戳扫描对长素材是几百毫秒级；不缓存的话拖一次区间就要等好几秒。
缓存键带 mtime_ns + size，素材被替换掉会自然失效，不用手动清。
"""

from pathlib import Path

from ...domain.render.assets import MediaDetails, MediaProbe

from .probe import probe


class FFprobeMediaProbe(MediaProbe):
    def __init__(self) -> None:
        self._cache: dict[tuple[str, int, int], MediaDetails] = {}

    def details_of(self, path):
        key = self._key_of(path)
        cached = self._cache.get(key) if key else None
        if cached is not None:
            return cached
        info = probe(path)
        details = MediaDetails(
            width=info.video.width if info.video else 0,
            height=info.video.height if info.video else 0,
            frame_count=info.frame_count,
            has_audio=info.has_audio,
            has_video=info.has_video,
            fps=str(info.fps),
        )
        if key:
            self._cache[key] = details
        return details

    @staticmethod
    def _key_of(path) -> tuple[str, int, int] | None:
        """文件身份的键：同一个文件内容没变就复用，换文件/被覆盖会重新探。"""
        target = Path(path)
        try:
            stat = target.stat()
        except OSError:
            return None
        return str(target.resolve()), stat.st_mtime_ns, stat.st_size
