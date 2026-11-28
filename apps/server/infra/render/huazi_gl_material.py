"""动画花字的 GL 预览材料：查就绪 / 踢子进程 / 状态机。

材料落 `<huazi cache>/gl/<baked key>/{motions.json, manifest.json}`（manifest 最后写=就绪）。
key 直接用 `HuaziBaker.key_of(overlay, preset)`（和 2D 烘焙同一把），字图不复制——前端按
`motions.json` 里的文件名走 `/api/subtitles/huazi/char/<name>`，读现有 `chars/` 缓存。

状态机照 `effect_gl_material` 的模板：new → running（子进程）→ done / failed。
单飞、60s 超时、退出码非 0/无 manifest 都算 failed（该行永久回退 2D、不再 pending）；
`MATERIAL_REVISION` 让旧格式材料自动失效重生成。
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

WORKER = Path(__file__).with_name("huazi_gl_worker.py")
CREATE_NO_WINDOW = 0x08000000
TIMEOUT_SEC = 60.0
#: 几何/采样格式改了就要升：旧 manifest 版本对不上 → 整份 GL 材料重生成
#: hg2：只生成前 frames-1 帧（最后一帧/定格图 CPU 用整行栅格裁切，归 2D 层）
MATERIAL_REVISION = "hg2"


def queue_of(factory) -> "HuaziGlMaterialQueue":
    """一个花字栅格器一份队列：挂在 factory 上跟着它的生命周期走。"""
    queue = getattr(factory, "_huazi_gl_queue", None)
    if queue is None:
        queue = HuaziGlMaterialQueue(factory)
        setattr(factory, "_huazi_gl_queue", queue)
    return queue


def attach(state, factory, baker, overlay, preset, fps) -> tuple[dict | None, bool]:
    """返回 (gl 块 or None, gl_pending)。

    `baker` 是当前 fps 的 `HuaziBaker`（只借它的 key_of）。任何异常都当"没有 GL"，
    不影响 2D 花字预览 —— 预览接口不能因为 GL 材料出问题 500。
    """
    try:
        key = baker.key_of(overlay, preset)
        queue = queue_of(factory)
        status = queue.status(key)
        if status == "done":
            return queue.item(key), False
        if status == "new":
            queue.request(state, key, overlay, fps)
            return None, True
        if status == "running":
            return None, True
    except Exception:  # noqa: BLE001 —— 参数表/字体/队列坏了也只是回退 2D
        return None, False
    return None, False


class HuaziGlMaterialQueue:
    """材料生成的状态机；同一时间只跑一个子进程（和 2D 烘焙队列同策略）。"""

    def __init__(self, factory) -> None:
        self.factory = factory
        self.cache_dir = Path(factory.cache_dir)
        self._entries: dict[str, dict] = {}
        self._lock = threading.Lock()

    def status(self, key: str) -> str:
        if self._manifest(key) is not None:
            return "done"
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            return "new"
        if entry["status"] != "running":
            return entry["status"]
        return self._poll(key, entry)

    def request(self, state, key: str, overlay, fps) -> None:
        if self._manifest(key) is not None:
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
            payload_path = self._write_payload(state, key, overlay, fps)
            self._entries[key] = {"status": "running", "started": time.monotonic(),
                                  "payload": payload_path}
        self._spawn(key, payload_path)

    def _refresh_running(self) -> None:
        """先把旧 key 的 running 收尾：否则一个已经跑完、但没人再查的行会永久占着单飞锁。

        预览请求只轮询「当前这批行」，换行/改字后旧 key 可能再也不出现 —— 不刷新的话
        新行会一直 pending 到重启。
        """
        with self._lock:
            running = [(key, entry) for key, entry in self._entries.items()
                       if entry["status"] == "running"]
        for key, entry in running:
            self._poll(key, entry)

    def item(self, key: str) -> dict | None:
        """manifest 就绪才返回 gl 块；前端拿到才走 GL。"""
        manifest = self._manifest(key)
        if manifest is None:
            return None
        return {
            "key": key,
            "canvas": [int(value) for value in manifest["canvas"]],
            "left": int(manifest["left"]),
            "top": int(manifest["top"]),
            "frame_count": int(manifest["frame_count"]),
            "motions_url": f"/api/subtitles/huazi/gl/{key}/motions.json",
        }

    # ---------- 内部 ----------

    def _poll(self, key: str, entry: dict) -> str:
        # 先看材料有没有写好：子进程可能是刚起（entry 里还没有 proc），但 manifest 已落盘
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

    def _write_payload(self, state, key: str, overlay, fps) -> Path:
        """子进程要的全部输入；路径/画布等从 app.state 和 factory 现取。"""
        config = getattr(state, "config", None)
        payload = {
            "huazi_styles_file": str(getattr(config, "huazi_styles_file", "") or ""),
            "text_animations_file": str(getattr(config, "text_animations_file", "") or ""),
            "fonts_dir": str(getattr(self.factory, "fonts_root", "") or ""),
            "texture_root": str(getattr(self.factory, "texture_root", "") or ""),
            "ffmpeg": self.factory.ffmpeg or "",
            "cache_dir": str(self.cache_dir),
            "key": key,
            "overlay": asdict(overlay),
            "fps_num": fps.numerator,
            "fps_den": fps.denominator,
        }
        folder = self.cache_dir / ".preview_gl"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def _gl_dir(self, key: str) -> Path:
        return self.cache_dir / "gl" / key

    def _manifest(self, key: str) -> dict | None:
        """读 manifest；版本对不上（旧缓存）也当没有，让 request 重生成。"""
        path = self._gl_dir(key) / "manifest.json"
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return manifest if manifest.get("revision") == MATERIAL_REVISION else None
