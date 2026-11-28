"""跨片子素材去重：记录每条素材（按内容哈希）已经被哪些片子用过。

解决的问题：同一条素材在一条片子里只用一次（提示词约束），但**跨片子**完全不管 ——
连着看几条，观众会发现同样的画面反复出现。
这里记一张"素材 → 用过它的片子"的表，配镜前把别的片子用过的素材排掉；
库不够时上层会放宽，不会把某一段配死。

键用**内容哈希**不用 asset_id：同一段素材复制到两个项目里是两个 id，
但观众看到的是同一段画面。
"""

from . import cache

VERSION = "1"
CACHE_NAME = "reuse_history.json"


def load_history(path) -> dict[str, set[str]]:
    """读表：{片子 key: {用过的素材内容哈希}}。没有文件就是空表。"""
    return cache.load(path, VERSION, lambda item: set(item or []))


def save_history(path, history: dict[str, set[str]]) -> None:
    cache.save(path, VERSION, history, dump=lambda hashes: sorted(hashes))


def avoid_for(film_key: str, history: dict[str, set[str]]) -> set[str]:
    """别的片子已经用过的素材哈希。本片自己上次用过的**不排**（重跑同一条片子不该改配法）。"""
    avoided: set[str] = set()
    for key, hashes in history.items():
        if key != film_key:
            avoided |= hashes
    return avoided


def record(history: dict[str, set[str]], film_key: str,
           hashes: set[str]) -> dict[str, set[str]]:
    """记下这条片子用了哪些素材（整条覆盖，重跑时旧记录不会留着）。"""
    history[film_key] = set(hashes)
    return history
