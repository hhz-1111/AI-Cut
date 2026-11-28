"""配镜结果缓存：同一个原片空镜段，输入没变就不再问模型。

为什么能缓存：模型挑素材的输入是**确定的** —— 文案、候选素材画像、这条片子的
风格、已经用过哪些、给模型的指导语。这些都没变，答案就没必要重买一次。
键里还带了模型名和提示词版本：提示词一改，老缓存自动失效。

注意这是**逐段缓存**，不是整条片子缓存：
  · 加一条新素材 → 只有候选列表变了的段重算
  · 改一句文案 → 只有那一段重算
  · 重跑同一条片子 → 0 次模型调用

并发：配镜现在分块并发问模型，几个线程会同时读写这张表、同时落盘。
读写和落盘加锁；**锁里不调模型** —— 不同段本来就该各问各的。

缓存文件：`workspace/matching_picks_cache.json`。
"""

import json
import threading

from ...domain.video.match import Pick
from ...domain.video.materials import MaterialProfile
from . import cache
from . import vision

from ..project.cache_fs import cache_key
VERSION = "2"


def cached_chooser(inner, path, *, model: str, prompt_version: str,
                   layout: str = ""):
    """给真正的 chooser 套一层缓存。返回的 chooser 上带 stats（hits/misses）。"""
    # 调用方传的还是 import 到的老 MODEL 时，按当前 provider 的模型算缓存 key：
    # 切了模型服务旧选择必须失效（请求层也会换成当前模型）。
    model = vision.current_model() if model == vision.MODEL else model

    cached = cache.load(path, VERSION, lambda item: item)
    stats = {"hits": 0, "misses": 0}
    lock = threading.Lock()

    def choose(script_text: str, candidates: list[MaterialProfile], wanted: int,
               used: dict[str, int] | None = None, hint: str = "") -> list[Pick]:
        key = _key(script_text, candidates, wanted, used or {}, hint, model,
                   prompt_version, layout)
        hit = _take(cached, lock, stats, key)
        if hit is not None:
            return hit

        picks = inner(script_text, candidates, wanted, used or {}, hint)
        _remember(cached, lock, path, key, picks)
        return picks

    choose.stats = stats
    return choose


def _take(cached: dict, lock: threading.Lock, stats: dict, key: str) -> list[Pick] | None:
    """锁里只查表、记一笔命中/未命中；**不在锁里调模型**。"""
    with lock:
        item = cached.get(key)
        stats["hits" if item is not None else "misses"] += 1
    return None if item is None else _picks(item)


def _remember(cached: dict, lock: threading.Lock, path, key: str,
              picks: list[Pick]) -> None:
    with lock:
        cached[key] = {"picks": [{"asset_id": item.asset_id, "why": item.why}
                                 for item in picks]}
        cache.save(path, VERSION, cached)


def _key(script_text: str, candidates: list[MaterialProfile], wanted: int,
         used: dict[str, int], hint: str, model: str, prompt_version: str,
         layout: str = "") -> str:
    payload = {
        "model": model,
        "prompt": prompt_version,
        "script": script_text,
        "wanted": wanted,
        "used": sorted(used.items()),
        "hint": hint,
        "layout": layout,
        "candidates": [_candidate(item) for item in candidates],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return cache_key(raw, digest_len=None, algo="sha256")


def _candidate(profile: MaterialProfile) -> dict:
    """候选里所有会影响模型判断的字段。少一个都可能导致拿错缓存。"""
    return {
        "asset_id": profile.asset_id,
        "content_hash": profile.content_hash,
        "project": profile.project,
        "group": profile.group,
        "strategy": profile.strategy,
        "intents": list(profile.intents),
        "summary": profile.summary,
        "frames": profile.frames,
    }


def _picks(item: dict) -> list[Pick]:
    return [Pick(asset_id=str(row.get("asset_id", "")), why=str(row.get("why", "")))
            for row in (item or {}).get("picks") or []]
