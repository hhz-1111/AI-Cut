"""动画花字的预览后台烘焙：请求只查缓存，没烘好先退回 ASS 文字。

和静态花字（`huazi_preview_queue`）分开：动画花字要逐字变换 + 编码带 alpha 的
帧序列，走 ffmpeg，比单张 PNG 重；这里单独一条线程，避免和静态 PNG 抢队列。
"""

import threading
from concurrent.futures import ThreadPoolExecutor

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="huazi-anim")
_LOCK = threading.Lock()
_RUNNING: set[str] = set()
_FAILED: set[str] = set()


def cached(baker, spec, preset):
    """已经烘好的返回 BakedHuazi；没烘好返回 None（不现烘）。"""
    try:
        return baker.cached(spec, preset)
    except Exception:  # noqa: BLE001 —— 参数表/字体异常只影响这一行
        return None


def request(baker, spec, preset) -> None:
    key = baker.key_of(spec, preset)
    with _LOCK:
        if key in _RUNNING or key in _FAILED:
            return
        _RUNNING.add(key)

    def work() -> None:
        try:
            if baker.bake(spec, preset) is None:
                with _LOCK:
                    _FAILED.add(key)
        except Exception:  # noqa: BLE001 —— 单行失败不能拖垮预览
            with _LOCK:
                _FAILED.add(key)
        finally:
            with _LOCK:
                _RUNNING.discard(key)

    _EXECUTOR.submit(work)


def failed(baker, spec, preset) -> bool:
    """只查这个动画花字是不是已经烘失败了；不改队列行为、不重试。

    失败一次就记在 `_FAILED` 里（同进程不再重试）；预览层据此给一条提醒，
    别让用户以为花字被动画顶掉了。
    """
    try:
        key = baker.key_of(spec, preset)
    except Exception:  # noqa: BLE001 —— 参数表/字体异常也等于烘不出来
        return True
    with _LOCK:
        return key in _FAILED
