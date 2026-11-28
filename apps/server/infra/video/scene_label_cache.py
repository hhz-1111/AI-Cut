"""给"原片分类打标"结果加落盘缓存。

为什么单独一层：打标是**一次串行模型调用**（实测 32.6 秒），而它的输入只有
"每段文案 + 每段画面描述"这两列文字。重排一次（比如别的片子让计划缓存失效、
或者用户点了重新分析）如果还要再等这 32 秒，划不来。

缓存键 = 打标提示词版本 + 分类清单指纹 + 模型名 + 这两列文字的内容哈希。
文案/画面描述变了自动换 key；分类名或说明一改也整体作废（用户改了分类说明，
AI 的判定标准就变了）。

**分类指纹放在每条记录的 key 里，不放在整份缓存的 version 里**（2026-11-06 修）：
以前 version 带分类指纹，A 项目跑一次、B 项目跑一次就会互相把整份缓存文件作废，
两个项目交替分析时每次都要重新打标 32 秒。现在同一份文件里每个项目各存各的 key。

**全空结果不缓存**（2026-11-20 修）：模型偶尔整批空回/回的分类全不在清单里，
以前会把"14 段全是空 strategy"写进缓存，之后每次分析都复用空标签，计划只能走
文案兜底。现在全空当"这次没打成"：重试一次，两次都空就不写盘；读缓存时碰到
历史坏条目也当未命中并清掉。
"""

import json

from . import cache
from .scene_labeler import PROMPT_VERSION, category_signature
from .scene_labeler import label_units as _label_units
from .vision import MODEL, current_model

from ..project.cache_fs import cache_key
#: 2→3：分类指纹从"整份 version"挪到"每条 key"，旧 key 格式作废
CACHE_VERSION = "3"


def label_units_cached(key: str, units: list[tuple[str, str]], project, path,
                       *, model: str = MODEL) -> list[dict]:
    """和 `scene_labeler.label_units` 同接口：同样输入只真问一次模型，全空不缓存。

    默认模型跟当前 provider 走：切了模型服务旧打标缓存必须失效。
    """
    model = current_model() if model == MODEL else model
    version = "|".join((CACHE_VERSION, PROMPT_VERSION, model))
    items = cache.load(path, version, lambda item: list(item or []))
    digest = _digest(units, category_signature(project))
    cached = items.get(digest)
    if cached is not None and not _has_strategy(cached):
        # 历史坏条目（全空 strategy）：清掉当没命中，别再让空标签污染计划。
        items.pop(digest, None)
        cache.save(path, version, items)
        cached = None
    if cached is not None:
        return cached

    result = _label_twice(key, units, project, model)
    if not _has_strategy(result):
        return result
    items[digest] = result
    cache.save(path, version, items)
    return result


def _label_twice(key: str, units, project, model: str) -> list[dict]:
    """模型偶尔整批空回：再给一次机会；两次都空就返回空（不缓存，下次重打）。"""
    result = _label_units(key, units, project, model=model)
    if _has_strategy(result):
        return result
    return _label_units(key, units, project, model=model)


def _has_strategy(labels) -> bool:
    """至少一条有效分类才算打成；部分空是正常情况，只有全空才算坏。

    同时认老格式的 `category` 键（旧缓存/旧调用方），免得把有效结果误判成空。
    """
    for item in labels or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("strategy") or item.get("category") or "").strip():
            return True
    return False


def _digest(units: list[tuple[str, str]], category: str) -> str:
    """输入是这些文字 + 本项目分类清单；顺序也要算进去（段序变了结果就不能混用）。"""
    payload = {"categories": category,
               "units": [[text or "", scene or ""] for text, scene in units]}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return cache_key(raw, digest_len=32, algo="sha256")
