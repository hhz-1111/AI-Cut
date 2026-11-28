"""花字 PNG 的后台栅格队列（只给预览用，出片仍同步栅格）。

为什么要有：花字一行整画布栅格约 2 秒，3 行就是 6 秒；以前在 preview.ass 请求里
同步做，用户拖一下字号就要等一次。现在请求只查缓存：
  · 有图 → 正常返回花字层；
  · 没图 → 这一行先退回 ASS 文字，后台线程栅格，前端轮询下一轮拿到图。
"""

import threading
from concurrent.futures import ThreadPoolExecutor

#: 花字栅格是 CPU 重活；两路并行足够，再多会抢渲染/预览的核。
_MAX_WORKERS = 2
_EXECUTOR = ThreadPoolExecutor(max_workers=_MAX_WORKERS, thread_name_prefix="huazi-preview")
_LOCK = threading.Lock()
_RUNNING: set[str] = set()
_FAILED: set[str] = set()


def cache_path(factory, spec):
    """这一行花字 PNG 的落盘位置；键算不出来返回 None。"""
    try:
        key = factory.key_of(spec)
    except Exception:  # noqa: BLE001 —— 参数表/贴图异常只影响这一行
        return None
    if not key:
        return None
    return factory.cache_dir / f"{key}.png"


def is_cached(factory, spec) -> bool:
    target = cache_path(factory, spec)
    return bool(target and target.is_file() and target.stat().st_size > 0)


def request(factory, spec) -> None:
    """没缓存就排后台栅格；同一张图不重复排队，失败的不再反复重试。"""
    target = cache_path(factory, spec)
    if target is None:
        return
    key = target.stem
    with _LOCK:
        if target.is_file() or key in _RUNNING or key in _FAILED:
            return
        _RUNNING.add(key)

    def work() -> None:
        try:
            factory(spec)
        except Exception:  # noqa: BLE001 —— 单行失败不能拖垮预览
            with _LOCK:
                _FAILED.add(key)
        finally:
            with _LOCK:
                _RUNNING.discard(key)

    _EXECUTOR.submit(work)


