"""项目打开后的 540p 代理预热：后台排队，同一素材不重复转。

为什么不放在 `/media/file` 请求里：第一次播放要等 ffmpeg 转完（约 0.8 秒/分钟素材），
用户会看到黑一下。项目加载时提前排队，用户点到素材时大多已经好了。
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .preview_proxy import PROFILE_540P, proxy_of

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="proxy-warm")
_LOCK = threading.Lock()
_RUNNING: set[str] = set()
_FAILED: set[str] = set()


def _key(source: Path, profile: str, source_height: int | None) -> str:
    stat = source.stat()
    height = f"|h={source_height}" if source_height else ""
    return f"{source.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{profile}{height}"


def request(workspace, source, codec: str, profile: str = PROFILE_540P,
            source_height: int | None = None) -> bool:
    """没缓存就排后台；已在跑/已失败的不重复排队。返回是否真的排了。"""
    source = Path(source)
    if not source.is_file():
        return False
    key = _key(source, profile, source_height)
    with _LOCK:
        if key in _RUNNING or key in _FAILED:
            return False
        _RUNNING.add(key)

    def work() -> None:
        try:
            if source_height is None:
                proxy_of(workspace, source, codec, profile=profile)
            else:
                proxy_of(workspace, source, codec, profile=profile,
                         source_height=source_height)
        except Exception:  # noqa: BLE001 —— 预热失败不影响正常请求（请求时会再试）
            with _LOCK:
                _FAILED.add(key)
        finally:
            with _LOCK:
                _RUNNING.discard(key)

    _EXECUTOR.submit(work)
    return True
