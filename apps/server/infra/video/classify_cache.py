"""按镜头缓存"讲话/做动作/其他"的判断结果（含结构化证据）。

为什么：`/match` 会逐镜头调模型判类别。同一条片子重跑分析，
不该把同样的镜头再问一遍（一条 60 秒片子十几帧 × 两次，白花一份钱）。

key = 源片内容指纹 + 镜头起止帧 + 提示词版本 + 模型名。
源片换了（内容变了）自动失效；只是改文件名不影响。

并发：检测现在是 4 个线程同时判镜头，缓存的读写和落盘都要加锁；但**不在锁里
调模型** —— 同一个镜头万一被几个线程同时问到，只让一个去问，别的等它就好。
"""

import hashlib
import threading
from concurrent.futures import Future
from pathlib import Path
from ..project.json_io import read_json_or, write_json_atomic

from ...domain.video import Shot
from ...domain.video.brolls import ShotVerdict, evidence_of
from . import classify

#: 缓存文件结构版本。条目形状一变就 +1：旧条目当未命中，别把半个判断塞回去。
CACHE_VERSION = "2"


class CachedShotClassifier:
    """包在真正的分类器外面；命中就不调模型。"""

    def __init__(self, inner, cache_path, model: str = "",
                 prompt_version: str = classify.PROMPT_VERSION) -> None:
        self.inner = inner
        self.path = Path(cache_path)
        self.model = model
        self.prompt_version = prompt_version
        self._items: dict[str, list] | None = None
        self._hashes: dict[str, tuple[tuple, str]] = {}
        # _items / _hashes / 落盘都归它管；正在算的镜头另记在 _running。
        self._lock = threading.Lock()
        self._running: dict[str, Future] = {}

    def __call__(self, video: str, shot: Shot, fps) -> ShotVerdict:
        key = self._key_of(video, shot)
        with self._lock:
            items = self._load()
            cached = _verdict_of_entry(items.get(key))
            if cached is not None:
                return cached
            running = self._running.get(key)
            owner = running is None
            if owner:
                running = Future()
                self._running[key] = running
        if not owner:
            return self._joined(running, video, shot, fps)
        return self._compute(key, running, video, shot, fps)

    def _key_of(self, video: str, shot: Shot) -> str:
        return f"{self._hash_of(video)}|{shot.start_frame}|{shot.end_frame}|" \
               f"{self.prompt_version}|{self.model}"

    def _joined(self, running: Future, video: str, shot: Shot, fps) -> ShotVerdict:
        """等先动手的那个线程算完。它失败了就自己补一次，别让这个镜头卡住。"""
        try:
            return running.result()
        except Exception:  # noqa: BLE001 —— 先算的那次失败了，这里自己再问一遍
            return self.inner(video, shot, fps)

    def _compute(self, key: str, running: Future, video: str, shot: Shot,
                 fps) -> ShotVerdict:
        """真正调模型。锁外调，算完再把结果写进缓存、叫醒等着的线程。"""
        try:
            verdict = self.inner(video, shot, fps)
        except Exception as exc:  # noqa: BLE001 —— 失败也要叫醒等的人
            with self._lock:
                self._running.pop(key, None)
            running.set_exception(exc)
            raise

        with self._lock:
            items = self._load()
            items[key] = _entry_of(verdict)
            self._save(items)
            self._running.pop(key, None)
        running.set_result(verdict)
        return verdict

    def _hash_of(self, video: str) -> str:
        target = Path(video)
        try:
            stat = target.stat()
        except OSError:
            return ""
        marker = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self._hashes.get(video)
            if cached and cached[0] == marker:
                return cached[1]
        digest = hashlib.sha256()
        with open(target, "rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        value = digest.hexdigest()
        with self._lock:
            self._hashes[video] = (marker, value)
        return value

    def _load(self) -> dict[str, list]:
        if self._items is None:
            self._items = self._read()
        return self._items

    def _read(self) -> dict[str, list]:
        data = read_json_or(self.path, {})
        items = data.get("items") if isinstance(data, dict) else {}
        return items if isinstance(items, dict) else {}

    def _save(self, items: dict[str, list]) -> None:
        write_json_atomic(self.path, {"version": CACHE_VERSION, "items": items},
                          indent=None)


def verdicts_of(path, digest: str) -> dict[tuple[int, int], ShotVerdict]:
    """读整份逐镜头缓存，只留"这条片子 + 当前提示词口径"的条目。

    给"文案强制换镜"用：它要知道每个镜头当时判出来的 evidence（full_body/talk 等），
    但检测结果只存了 kind/scene。读不到就返回空，调用方退回 scene 兜底判断。
    """
    data = read_json_or(Path(path), {})
    items = data.get("items") if isinstance(data, dict) else {}
    found: dict[tuple[int, int], ShotVerdict] = {}
    for key, entry in (items or {}).items():
        parts = str(key).split("|")
        if len(parts) < 5 or parts[0].lower() != str(digest or "").lower():
            continue
        if parts[3] != classify.PROMPT_VERSION:
            continue
        verdict = _verdict_of_entry(entry)
        if verdict is None:
            continue
        try:
            found[(int(parts[1]), int(parts[2]))] = verdict
        except ValueError:
            continue
    return found


def _entry_of(verdict: ShotVerdict) -> list:
    return [verdict.kind, verdict.scene, verdict.reason, dict(verdict.evidence)]


def _verdict_of_entry(entry) -> ShotVerdict | None:
    """缓存条目 → ShotVerdict；形状不对（旧版本）当未命中，不猜。"""
    if not isinstance(entry, list) or len(entry) < 4:
        return None
    kind, scene, reason, evidence = entry[0], entry[1], entry[2], entry[3]
    if not (isinstance(kind, str) and isinstance(scene, str) and isinstance(reason, str)):
        return None
    normalized = evidence_of(evidence)
    if normalized is None:
        return None
    return ShotVerdict(kind=kind, scene=scene, reason=reason, evidence=normalized)
