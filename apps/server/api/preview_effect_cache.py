"""预览 `effects_of` 的逐行查询缓存（Step 2，`CUT_PREVIEW_QUERY_CACHE=0` 关，默认开）。

为什么需要：测量显示预览 12~13ms 里 `effects_of` 占 9.7~10.4ms，而大头是同一行被反复
重算——`baker.key_of`（每次都要算 `preset.digest` + `assets.digest`，0.44~0.56ms/次）
每行每请求要算 2~4 次，外加 `_existing` 的文件 stat 和 GL 材质的 manifest 读。行内容
没变时这些结果完全一样，缓存"行指纹 → 已解析结果"后整段查询直接跳过（命中路径 ~0.1ms/行）。

**不缓存"未就绪"**：pending / GL 材料未就绪的结果一律不缓存，下一轮自然重新查，
不会返回陈旧 pending/done。命中时还会轻量校验文件仍在（still.png + 末帧 + GL manifest），
烘焙缓存被 GC/prune 清掉时立刻 miss 重查。

缓存条目按 LRU 上限回收；任何异常都吞掉并降级为"这次不缓存"，绝不能让预览接口失败。
"""

import copy
import dataclasses
import threading
import time
import weakref
from collections import OrderedDict

from ..infra.render.effect_bake import EFFECT_REVISION

from ..infra.project.cache_fs import cache_key
#: 命中结果最多保留多久（秒）：文件校验之外的兜底，防外部替换同 key 缓存
TTL_SEC = 300.0
#: 素材/参数指纹的进程内缓存时长：assets.digest 要打开效果包 zip（0.36ms），
#: 10s 内复用；换包/换贴图最多 10s 后生效（期间 clear 整表）
ASSETS_TTL_SEC = 10.0
#: 条目上限：一行一条（item 约 1KB + 几个路径），256 条 < 1MB
MAX_ENTRIES = 256


def cache_for(state):
    """按 `state.config.preview_query_cache` 开关取缓存；关着/异常都返回 None。"""
    try:
        config = getattr(state, "config", None)
        if not getattr(config, "preview_query_cache", False):
            return None
        cache = getattr(state, "_preview_effect_cache", None)
        if cache is None:
            cache = PreviewEffectCache()
            setattr(state, "_preview_effect_cache", cache)
        return cache
    except Exception:  # noqa: BLE001 —— 缓存装配失败就当没开
        return None


class PreviewEffectCache:
    """LRU + TTL 的行查询缓存；所有公开方法都不抛异常（失败 = 没命中）。"""

    def __init__(self, max_entries: int = MAX_ENTRIES, ttl_sec: float = TTL_SEC,
                 assets_ttl_sec: float = ASSETS_TTL_SEC) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_sec = ttl_sec
        self.assets_ttl_sec = assets_ttl_sec
        self._entries: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._assets: dict = {}
        self._presets: dict = {}
        self._namespaces: dict = {}
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.clears = 0

    # ---------- 公开接口 ----------

    def key_for(self, baker, spec, canvas, quality: int, gl: bool, fps,
                project_fps=None) -> tuple | None:
        """算缓存键：行指纹 + 画布/画质/gl/烘焙帧率/工程帧率 + 效果表与素材命名空间。

        指纹用 `sha1(repr(spec))`：RowEffectSpec 是 frozen dataclass，repr 覆盖全部字段
        （行文字/样式/动画/位置/花字/高亮/画布/帧数/进度），**以后加字段自动进指纹**。
        工程帧率也要进键：返回的 start_sec/end_sec 按工程 fps 换算，25fps 和 30fps 工程
        的同一行秒数不一样。
        """
        try:
            preset = baker.catalog.get(spec.effect_id)
            namespace = self._namespace(baker, preset)
            if namespace is None:
                return None
            fingerprint = _fingerprint(spec)
            project = project_fps or fps
            return (fingerprint, int(canvas[0]), int(canvas[1]), int(quality), bool(gl),
                    int(fps.numerator), int(fps.denominator),
                    int(project.numerator), int(project.denominator), namespace)
        except Exception:  # noqa: BLE001 —— 参数表/素材坏了：这次不用缓存
            return None

    def get(self, key):
        """命中返回 item 的副本；文件被删/过期/异常都当 miss。"""
        try:
            now = time.monotonic()
            with self._lock:
                entry = self._entries.get(key)
                if entry is None:
                    self.misses += 1
                    return None
                if entry["expires"] < now:
                    self._entries.pop(key, None)
                    self.misses += 1
                    return None
            if not all(path.is_file() for path in entry["paths"]):
                with self._lock:
                    self._entries.pop(key, None)
                self.misses += 1
                return None
            with self._lock:
                self._entries.move_to_end(key)
                self.hits += 1
            return copy.deepcopy(entry["item"])
        except Exception:  # noqa: BLE001 —— 缓存坏了当没命中
            return None

    def put(self, key, item, paths) -> bool:
        """存一条"就绪"结果；只允许 effects_of 在确认烘好/GL 就绪后调用。"""
        try:
            target = [path for path in paths if path is not None]
            if not target or not all(path.is_file() for path in target):
                return False
            with self._lock:
                self._entries[key] = {"item": copy.deepcopy(item),
                                      "paths": target,
                                      "expires": time.monotonic() + self.ttl_sec}
                self._entries.move_to_end(key)
                while len(self._entries) > self.max_entries:
                    self._entries.popitem(last=False)
                    self.evictions += 1
            return True
        except Exception:  # noqa: BLE001
            return False

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self.clears += 1

    def stats(self) -> dict:
        with self._lock:
            return {"entries": len(self._entries), "hits": self.hits,
                    "misses": self.misses, "evictions": self.evictions,
                    "clears": self.clears, "maxEntries": self.max_entries,
                    "ttlSec": self.ttl_sec}

    # ---------- 内部 ----------

    def _namespace(self, baker, preset) -> tuple | None:
        """效果表指纹 + 素材指纹；素材指纹变化（换包/换贴图）→ 清空整表。"""
        preset_token = self._preset_token(preset)
        assets_token = self._assets_token(baker, preset)
        namespace = (EFFECT_REVISION, preset.id, preset_token, assets_token)
        previous = self._namespaces.get(preset.id)
        if previous is not None and previous != namespace:
            self.clear()
        self._namespaces[preset.id] = namespace
        return namespace

    def _preset_token(self, preset) -> str:
        """参数表指纹：EffectPreset 是启动时加载的 frozen 对象，同一对象只算一次。

        用弱引用核对"还是同一个 preset 对象"：测试里多份 catalog 的 id 可能复用，
        对不上就重算，避免把旧 params 指纹当新对象用。
        """
        key = id(preset)
        cached = self._presets.get(key)
        if cached is not None and cached[0]() is preset:
            return cached[1]
        try:
            token = preset.digest()
        except Exception:  # noqa: BLE001 —— 参数表坏了：让 key_for 也失败（不缓存）
            raise
        try:
            self._presets[key] = (weakref.ref(preset), token)
        except TypeError:  # noqa: BLE001 —— 不支持弱引用就每次重算
            return token
        return token

    def _assets_token(self, baker, preset) -> str:
        assets = getattr(baker, "assets", None)
        if assets is None:
            return "none"
        key = (id(assets), preset.id)
        now = time.monotonic()
        cached = self._assets.get(key)
        if cached is not None and cached[1] > now:
            return cached[0]
        try:
            token = str(assets.digest(preset))
        except Exception:  # noqa: BLE001 —— 素材坏了一律当"变了"，宁可不缓存
            return "error"
        self._assets[key] = (token, now + self.assets_ttl_sec)
        return token


def _fingerprint(spec) -> str:
    """行指纹：sha1(repr(去掉 id 的 spec))。

    去掉 `id` 是为了和 `baker.key_of` 的口径一致——key_of 不看 id，只有纯字段变化才
    应该 miss；id 只是"第几行/起始帧"的标签，不该单独让缓存失效。
    """
    stripped = spec
    try:
        stripped = dataclasses.replace(spec, id="")
    except Exception:  # noqa: BLE001 —— 不是 dataclass（测试替身）就按原样
        stripped = spec
    return cache_key(repr(stripped), digest_len=16)
