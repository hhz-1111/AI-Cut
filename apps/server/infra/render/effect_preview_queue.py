"""预览用的后台烘焙队列：预览请求只查缓存 / 踢一脚，不等烘焙算完。

为什么要另起子进程（纯字幕行）：预览烘焙是纯 CPU 的 numpy，放在服务进程线程里
会抢 GIL，用户在编辑器里一选动画，整个预览（JASSUB + 视频）就开始卡。
子进程写同一个缓存目录，父进程下次轮询直接命中缓存。花字+特效行仍走线程
（花字工厂初始化太重，暂不搬）。

状态机：new → running（子进程/线程在算）→ done（缓存命中）或 failed（不再重试）。
出片不走这里（`RowEffectBaker.bake` 同步烘，失败要能回退施工单）。
"""

import json
import os
import subprocess
import sys
import threading
from dataclasses import asdict
from pathlib import Path

WORKER = Path(__file__).with_name("effect_bake_worker.py")
CREATE_NO_WINDOW = 0x08000000


class PreviewBakeQueue:
    """一个烘焙器配一个队列；状态按缓存 key 记。"""

    def __init__(self, baker) -> None:
        self.baker = baker
        #: 花字+特效行的线程分支专用：延迟构造，避免和 baker 互相引用死循环
        self._cpu = None
        self._running: set[str] = set()
        self._failed: set[str] = set()
        self._active: dict | None = None
        self._lock = threading.Lock()

    def cached(self, spec, fps):
        """已经烘好的直接返回（只查缓存，不现烘）。"""
        key = self._key(spec, fps)
        if key is None:
            return None
        done = self.baker._done.get(key)
        if done is not None:
            return done
        baked = self.baker._existing(key, spec)
        if baked is not None:
            self.baker._done[key] = baked
        return baked

    def status(self, spec, fps) -> str:
        self._poll()
        key = self._key(spec, fps)
        if key is None:
            return "failed"
        if self.cached(spec, fps) is not None:
            return "done"
        with self._lock:
            if key in self._failed:
                return "failed"
            if key in self._running:
                return "running"
        return "new"

    def request(self, spec, fps) -> None:
        """起后台任务（纯字幕行用子进程，花字行用线程）；同一时间只跑一个。"""
        self._poll()
        key = self._key(spec, fps)
        if key is None:
            return
        with self._lock:
            if key in self._running or key in self._failed:
                return
            if self._active is not None or self.cached(spec, fps) is not None:
                return
            self._running.add(key)
            if spec.huazi is not None:
                self._active = {"kind": "thread", "key": key, "spec": spec,
                                "fps": fps}
                use_thread = True
            else:
                self._active = {"kind": "proc", "key": key, "spec": spec,
                                "fps": fps}
                use_thread = False
        if use_thread:
            threading.Thread(target=self._thread_work, args=(key, spec, fps),
                             name=f"effect-{key}", daemon=True).start()
        else:
            self._spawn(key, spec, fps)

    def _key(self, spec, fps):
        try:
            return self.baker.key_of(spec, self.baker.catalog.get(spec.effect_id), fps)
        except Exception:  # noqa: BLE001 —— 参数表里没有这套特效
            return None

    def _poll(self) -> None:
        """子进程算完了就收尾：缓存有 → done，没有 → failed。"""
        with self._lock:
            active = self._active
        if not active or active.get("kind") != "proc":
            return
        proc = active.get("proc")
        if proc is not None and proc.poll() is None:
            return
        with self._lock:
            self._running.discard(active["key"])
            self._active = None
            if self.cached(active["spec"], active["fps"]) is None:
                self._failed.add(active["key"])
            payload_path = active.get("payload")
        if payload_path:
            Path(payload_path).unlink(missing_ok=True)

    def _spawn(self, key: str, spec, fps) -> None:
        payload = self._payload(spec, fps)
        folder = self.baker.cache_dir / ".preview"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        command = [sys.executable, str(WORKER), str(path)]
        flags = CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(command, creationflags=flags,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except OSError:
            with self._lock:
                self._failed.add(key)
                self._running.discard(key)
                self._active = None
            path.unlink(missing_ok=True)
            return
        with self._lock:
            if self._active and self._active.get("key") == key:
                self._active["proc"] = proc
                self._active["payload"] = str(path)

    def _payload(self, spec, fps) -> dict:
        assets = self.baker.assets
        renderer = self.baker.text_layers.renderer
        return {
            "catalog_path": str(self.baker.catalog.source),
            "texture_root": str(assets.texture_root or ""),
            "bundled_root": str(assets.bundled_root or ""),
            "fonts_dir": str(renderer.fonts_root or ""),
            "ffmpeg": self.baker.ffmpeg or "",
            "cache_dir": str(self.baker.cache_dir),
            "id": spec.id, "effect_id": spec.effect_id, "text": spec.text,
            "start_frame": spec.start_frame, "end_frame": spec.end_frame,
            "anim_frames": spec.anim_frames, "canvas_w": spec.canvas_w,
            "canvas_h": spec.canvas_h, "x": spec.x, "y": spec.y,
            "ink_height": spec.ink_height, "style": asdict(spec.style),
            "highlight": [dict(item) for item in getattr(spec, "highlight", ()) or ()],
            "preview_progress": list(spec.preview_progress or ()),
            "fps_num": fps.numerator, "fps_den": fps.denominator,
        }

    def _cpu_baker(self):
        """花字+特效行的预览烘培必须用 CPU，不能用出片那个 AutoEffectRenderer。

        这种行走父进程线程（花字工厂太重，不能搬子进程），而父进程 baker 的 renderer
        默认开批处理后是 GPU：单行 31 帧（540p）冷烘批处理 5.5s、CPU 只要 2.4s ——
        预览要的是快，不是出片吞吐。见 scripts/bench/bench_gold_preview_cost.py。
        """
        if self._cpu is None:
            from .effect_bake import RowEffectBaker

            self._cpu = RowEffectBaker(
                self.baker.catalog, self.baker.text_layers, self.baker.assets,
                self.baker.cache_dir, ffmpeg=self.baker.ffmpeg)
        return self._cpu

    def _thread_work(self, key: str, spec, fps) -> None:
        try:
            self._cpu_baker().bake(spec, fps)
        finally:
            with self._lock:
                self._running.discard(key)
                self._active = None
                if self.cached(spec, fps) is None:
                    self._failed.add(key)
