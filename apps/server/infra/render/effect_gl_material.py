"""GL 预览的材质材料缓存：查就绪 / 踢子进程 / 状态机。

材料落 `baker.cache_dir/<baked key>/gl/` —— 和 2D 烘焙共用同一个 key 目录：
文字/样式/位置改了 → key 变 → 新目录；`scripts/prune_effect_cache.py` 按 key
整目录清，GL 材料跟着清，不用另造一套缓存体系。

状态机：new → running（子进程）→ done（manifest 在）/ failed（不重试）。
单飞 + 60s 超时：预览每 1.2s 会重拉，材料不能无限 pending；超时、退出码非 0、
没有 manifest 都算 failed —— 这一行就永久走 2D，前端不用再反复重试它。
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

WORKER = Path(__file__).with_name("effect_gl_worker.py")
CREATE_NO_WINDOW = 0x08000000
TIMEOUT_SEC = 60.0
#: 文字层量化/标量算法改了就要升：旧 manifest 版本对不上 → 整份 GL 材料重生成
#: gl2：材料里多了雪花粒子层（`particle_%04d.png`），旧材料必须重生成，否则 GL 会少一层粒子
MATERIAL_REVISION = "gl2"


def queue_of(baker) -> "GlMaterialQueue":
    """一个烘焙器一份队列：挂在 baker 上跟着它的生命周期走。"""
    queue = getattr(baker, "_gl_preview_queue", None)
    if queue is None:
        queue = GlMaterialQueue(baker)
        setattr(baker, "_gl_preview_queue", queue)
    return queue


def attach(baker, spec, fps) -> tuple[dict | None, bool]:
    """返回 (gl 块 or None, gl_pending)。

    只有 snow 行有 GL 材质（gold 这次不接）。任何异常都当"没有 GL"，
    不影响 2D 预览 —— 预览接口不能因为 GL 材料出问题 500。
    """
    if getattr(spec, "effect_id", "") != "snow":
        return None, False
    try:
        queue = queue_of(baker)
        status = queue.state(spec, fps)
        if status == "done":
            return queue.item(spec, fps), False
        if status == "new":
            queue.request(spec, fps)
            return None, True
        if status == "running":
            return None, True
    except Exception:  # noqa: BLE001 —— 参数表/队列坏了也只是回退 2D
        return None, False
    return None, False


class GlMaterialQueue:
    """材料生成的状态机；同一时间只跑一个子进程（和 2D 预览烘焙队列同策略）。"""

    def __init__(self, baker) -> None:
        self.baker = baker
        self.cache_dir = Path(baker.cache_dir)
        self._entries: dict[str, dict] = {}
        self._lock = threading.Lock()

    def state(self, spec, fps) -> str:
        key = self._key(spec, fps)
        if key is None:
            return "failed"
        if self._manifest(key) is not None:
            return "done"
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            return "new"
        if entry["status"] != "running":
            return entry["status"]
        return self._poll(key, entry)

    def request(self, spec, fps) -> None:
        key = self._key(spec, fps)
        if key is None or self._manifest(key) is not None:
            return
        if self._gl_dir(key).is_dir():
            shutil.rmtree(self._gl_dir(key), ignore_errors=True)  # 旧版本/半成品
        self._refresh_running()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry["status"] in ("running", "failed"):
                return
            if any(item["status"] == "running" for item in self._entries.values()):
                return   # 单飞：下一轮轮询再踢
            payload_path = self._write_payload(key, spec, fps)
            self._entries[key] = {"status": "running", "started": time.monotonic(),
                                  "payload": payload_path}
        self._spawn(key, payload_path)

    def _refresh_running(self) -> None:
        """先给旧 key 的 running 收尾：不能让它把单飞锁永久占住。

        预览请求只轮询「当前这批行」；改文字/换行/撤销后旧 key 可能再也不出现，
        子进程虽然早跑完、entry 却一直停在 running → 新 key 永远 pending。
        所以在起新 key 前，把还挂着的 running 逐个按真实结果收尾（done/failed）。
        """
        with self._lock:
            running = [(key, entry) for key, entry in self._entries.items()
                       if entry["status"] == "running"]
        for key, entry in running:
            self._poll(key, entry)

    def item(self, spec, fps) -> dict | None:
        """manifest 就绪才返回 gl 块；前端拿到才走 GL。"""
        key = self._key(spec, fps)
        if key is None:
            return None
        manifest = self._manifest(key)
        if manifest is None:
            return None
        item = {
            "key": key,
            "canvas": [int(value) for value in manifest["canvas"]],
            "roi": [int(value) for value in manifest["roi"]],
            "frame_count": int(manifest["frame_count"]),
            "frame_url": f"/api/subtitles/effect/gl/{key}/{{index}}.png",
            "scalars_url": f"/api/subtitles/effect/gl/{key}/scalars.json",
        }
        if manifest.get("particles"):
            # 粒子层必须跟材料一起到；前端拿不到就会让这一行回退 2D，
            # 不允许"材质照画、粒子悄悄没有"（那会和 2D 烘焙帧/出片不一致）。
            item["particle_url"] = (f"/api/subtitles/effect/gl/{key}"
                                    f"/particle/{{index}}.png")
        return item

    # ---------- 内部 ----------

    def _poll(self, key: str, entry: dict) -> str:
        # 先看材料有没有写好：子进程可能刚结束（甚至刚起、entry 里还没有 proc），
        # 但 manifest 已落盘就是 done，不能因为拿不到 proc 就多等一轮/误判超时。
        if self._manifest(key) is not None:
            with self._lock:
                entry["status"] = "done"
            payload = entry.pop("payload", None)
            if payload is not None:
                Path(payload).unlink(missing_ok=True)
            return "done"
        proc = entry.get("proc")
        alive = proc is None or proc.poll() is None
        if alive and time.monotonic() - entry["started"] <= TIMEOUT_SEC:
            return "running"
        if alive and proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
        status = "done" if self._manifest(key) is not None else "failed"
        if status == "failed":
            shutil.rmtree(self._gl_dir(key), ignore_errors=True)  # 清掉半成品
        with self._lock:
            entry["status"] = status
        payload = entry.pop("payload", None)
        if payload is not None:
            Path(payload).unlink(missing_ok=True)
        return status

    def _spawn(self, key: str, payload_path: Path) -> None:
        flags = CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.Popen([sys.executable, str(WORKER), str(payload_path)],
                                    creationflags=flags, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except OSError:
            with self._lock:
                entry = self._entries.get(key)
                if entry is not None:
                    entry["status"] = "failed"
            payload_path.unlink(missing_ok=True)
            return
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                entry["proc"] = proc

    def _write_payload(self, key: str, spec, fps) -> Path:
        """字段直接复用 2D 烘焙队列那份，别抄第二份参数清单。"""
        payload = dict(self.baker.preview._payload(spec, fps))
        payload["key"] = key
        payload["frame_count"] = _frame_count(spec)
        folder = self.cache_dir / ".preview_gl"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def _key(self, spec, fps) -> str | None:
        try:
            return self.baker.key_of(spec, self.baker.catalog.get(spec.effect_id), fps)
        except Exception:  # noqa: BLE001 —— 参数表里没有这套特效
            return None

    def _gl_dir(self, key: str) -> Path:
        return self.cache_dir / key / "gl"

    def _manifest(self, key: str) -> dict | None:
        """读 manifest；版本对不上（旧缓存）也当没有，让 request 重生成。"""
        path = self._gl_dir(key) / "manifest.json"
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return manifest if manifest.get("revision") == MATERIAL_REVISION else None


def _frame_count(spec) -> int:
    """和 `CpuNumpyRenderer.frames` 数帧逻辑一致：预览采样表优先，否则 anim_frames+1。"""
    if spec.preview_progress:
        return len(spec.preview_progress)
    return spec.anim_frames + 1
