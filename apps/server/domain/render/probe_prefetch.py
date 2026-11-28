"""出片前先把素材探测并行跑掉。

为什么要它：施工单要问每条素材"多宽多高、多少帧"。探测一条 720p 素材
冷启动要 0.3~1.5 秒（里面还要逐帧实测帧率），十几条串行就是 8~9 秒 ——
这是"点了出片之后界面不动"的主要来源之一。

这里只做预热，**不负责报错**：真正的错误由后面的转换阶段按原来的口径说清楚，
这样产品的报错文案不会因为预热而变。
"""

from concurrent.futures import ThreadPoolExecutor

from .assets import AssetNotFound, AssetResolver, MediaProbe, collect_asset_ids

#: 同时探几条。探测是 IO/解码等待为主，4 路能把 9 秒压到 2~3 秒。
WORKERS = 4


def prefetch_details(timeline, resolver: AssetResolver, probe: MediaProbe) -> None:
    """把这条片子用到的素材先探一遍（并行）。已经在缓存里的会直接命中。"""
    asset_ids = collect_asset_ids(timeline)
    if len(asset_ids) < 2:
        return
    paths = _paths_of(asset_ids, resolver)
    if len(paths) < 2:
        return
    with ThreadPoolExecutor(max_workers=min(WORKERS, len(paths))) as pool:
        list(pool.map(lambda path: _warm(probe, path), paths))


def _paths_of(asset_ids, resolver: AssetResolver) -> list[str]:
    paths: list[str] = []
    for asset_id in asset_ids:
        try:
            paths.append(resolver.path_of(asset_id))
        except (AssetNotFound, KeyError, OSError):
            continue
    return paths


def _warm(probe: MediaProbe, path: str) -> None:
    """探一次只为填缓存；失败留给真正的转换阶段报错。"""
    try:
        probe.details_of(path)
    except Exception:  # noqa: BLE001 —— 预热失败不是错误，后面会按原口径再报一次
        return
