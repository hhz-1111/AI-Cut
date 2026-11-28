"""上传后自动读懂素材：入库是快活，AI 读画面是慢活，分开跑。

用户 2026-11-05 反馈的两个问题都在这里收口：
  · 上传接口要等 AI 读完才返回，看着像卡在上传；
  · AI 没读成功时文件其实已经进库了，界面上却没有"再读一次"的入口。

所以上传接口只负责把文件放进素材库，然后把它丢给这里的后台线程；
前端轮询状态，看到的是「AI 正在理解视频 / 没读懂 / 已读懂」。
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from ..infra.video.materials import load_cache, read_visual, save_cache

#: 状态只有这四种。idle = 还没读过（没 key、或者手动点了还没排上）
RUNNING = "running"
FAILED = "failed"
DONE = "done"
IDLE = "idle"

CACHE_NAME = "materials_profile.json"


def profile_cache_path(config):
    """素材画像缓存。按内容哈希索引，配镜和上传后的自动读懂共用这一份。"""
    return config.workspace_dir / CACHE_NAME


class MaterialProfiler:
    """后台读空镜画面。4 路并发（用户 2026-11-05 要求"素材画像并行"）。

    状态只在内存里：进程重启后没读完的素材就当没读，用户再点一次按钮就行。
    config_of 每次都取当前配置 —— 界面上改完 AI key 要能立刻用到，不能拿启动时那份。
    """

    def __init__(self, config_of, media_index) -> None:
        self._config_of = config_of
        self._media_index = media_index
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cut-profile")
        # RLock：_mark 会在持锁时被别的分支再调进来
        self._lock = threading.RLock()
        # 4 路并发读同一条缓存文件会互相覆盖，落盘这一步串行化
        self._cache_lock = threading.Lock()
        self._states: dict[str, dict] = {}
        # 同一份内容正在读时，后进来的同内容素材排队等结果，别重复花钱
        self._inflight: dict[str, list[str]] = {}

    @property
    def _config(self):
        return self._config_of()

    def submit(self, entries) -> list[str]:
        """把还没读过画面的素材排进后台。返回真正排上的 asset_id。

        已经有画像的跳过（同一段素材复制到两个项目里只问一次模型）；
        内容哈希拿不到的跳过 —— 连是什么文件都不知道，读了也没处存。
        """
        if not self._config.has_vision_key():
            return []
        queued: list[str] = []
        for entry in entries:
            digest = self._digest_of(entry)
            if not digest or digest in self._cache():
                continue
            with self._lock:
                waiters = self._inflight.get(digest)
                if waiters is not None:
                    waiters.append(entry.asset_id)
                    self._states[entry.asset_id] = {"state": RUNNING, "error": ""}
                    continue
                self._inflight[digest] = [entry.asset_id]
                self._states[entry.asset_id] = {"state": RUNNING, "error": ""}
            queued.append(entry.asset_id)
            self._pool.submit(self._read_one, entry, digest)
        return queued

    def statuses(self, entries) -> dict[str, dict]:
        """每条素材现在的状态。done 以画像缓存为准，内存里不单存一份。"""
        cache = self._cache()
        out: dict[str, dict] = {}
        for entry in entries:
            state = self._state_of(entry.asset_id)
            if state["state"] in (RUNNING, FAILED):
                out[entry.asset_id] = state
                continue
            done = self._digest_of(entry) in cache
            out[entry.asset_id] = {"state": DONE if done else IDLE, "error": ""}
        return out

    def _read_one(self, entry, digest: str) -> None:
        # 排上之后可能已经被同内容的后一条读过了，别再花一次钱
        if digest in self._cache():
            self._finish(digest, DONE)
            return
        try:
            project = self._config.projects.by_id(entry.project)
            visual = read_visual(entry.path, key=self._config.vision_api_key,
                                 project=project, category=entry.category)
        except Exception as exc:  # noqa: BLE001 —— 失败要落到状态上给人看，不能让线程悄悄死掉
            self._finish(digest, FAILED, _human_error(exc))
            return
        if not visual:
            self._finish(digest, FAILED, "模型没看懂这条画面，可以再读一次")
            return
        with self._cache_lock:
            cache = self._cache()
            cache[digest] = visual
            save_cache(self._cache_path(), cache)
        self._finish(digest, DONE)

    def _digest_of(self, entry) -> str:
        info = self._media_index.info_of(entry)
        return str((info or {}).get("content_hash", ""))

    def _cache(self) -> dict:
        return load_cache(self._cache_path())

    def _cache_path(self):
        return profile_cache_path(self._config)

    def _finish(self, digest: str, state: str, error: str = "") -> None:
        """一份内容读完了：同一份内容排队等着的每条素材一起出结果。"""
        with self._lock:
            asset_ids = self._inflight.pop(digest, [])
            for asset_id in asset_ids:
                self._states[asset_id] = {"state": state, "error": error}

    def _state_of(self, asset_id: str) -> dict:
        with self._lock:
            return dict(self._states.get(asset_id) or {"state": IDLE, "error": ""})


def _human_error(exc: Exception) -> str:
    """模型报错只留给人看的前半句。

    完整报错里常带整段 JSON（接口把响应体也拼进去了），塞进上传行会挤成一大坨；
    界面已经给了「重新读懂」，用户需要知道的是"key 不对"还是"额度没了"。
    """
    head = str(exc).split("\n")[0].split("{")[0].strip()
    return head[:120] or "AI 没读懂这条画面，可以再读一次"
