"""跨进程文件锁：两个进程（将来是两台机器）同时改同一个文件时排队。

**为什么需要**：素材库将来要放共享盘、多人共用。现在的锁（threading.Lock）只在本进程里
有效，两台机器同时"新建分类"会互相覆盖 `config/projects.json`。

做法：在**被保护文件旁边**放一个 `<文件名>.lock`，用 O_CREAT|O_EXCL 原子创建 ——
抢不到就隔一会儿再试，超过 timeout 抛人话。锁文件必须和被保护的文件在同一个盘上。

**局限（认了）**：进程被强杀会留下锁文件。所以超过 stale_sec 的锁文件当过期，直接清掉再抢。
"""

import contextlib
import os
import time
from pathlib import Path

#: 等多久拿不到就报错（秒）。改配置是秒级操作，10 秒足够排队了
DEFAULT_TIMEOUT_SEC = 10.0

#: 锁文件超过这么久没删，当成上一个进程死掉留下的，清掉重抢
DEFAULT_STALE_SEC = 60.0

POLL_SEC = 0.05


class LockTimeout(RuntimeError):
    """等锁超时。消息给人看：说清是哪个文件被占了。"""


@contextlib.contextmanager
def file_lock(path, timeout_sec: float = DEFAULT_TIMEOUT_SEC,
              stale_sec: float = DEFAULT_STALE_SEC):
    """拿到 `<path>.lock` 才进上下文，出来就放锁。"""
    target = Path(f"{path}.lock")
    target.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout_sec

    while True:
        try:
            handle = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _stale(target, stale_sec):
                target.unlink(missing_ok=True)
                continue
            if time.time() >= deadline:
                raise LockTimeout(
                    f"「{Path(path).name}」正被别的程序占用，等了 {timeout_sec:.0f} 秒还没轮到。"
                    f"先关掉另一个窗口再试；如果一直这样，删掉 {target.name} 再试") from None
            time.sleep(POLL_SEC)
            continue
        try:
            os.close(handle)
            yield
        finally:
            target.unlink(missing_ok=True)
        return   # 拿到过一次就结束：循环里再 yield 一次会报 "generator didn't stop" 


def _stale(path: Path, stale_sec: float) -> bool:
    try:
        return time.time() - path.stat().st_mtime > stale_sec
    except OSError:
        return False
