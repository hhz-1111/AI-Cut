"""字幕样式量测结果落盘。

样式是**源片的属性**：同一部片子重启服务后没必要再量一遍（量一次 7~12 秒）。
键带上源片修改时间/大小和参与量测的行文字，换片或换样本自然失效。

放 infra：它只碰磁盘，不关心量测算法（算法在 infra/subtitle 里，这里只是缓存）。
"""

import json
from pathlib import Path
from ..project.cache_fs import cache_key as _digest_key
from ..project.json_io import write_json_atomic

#: 量测算法/阈值改了要 +1，否则会拿旧结果当新结果。
VERSION = "1"
DIRNAME = ("cache", "style_probe")


def cache_key(path, samples, version: str = VERSION) -> str:
    """源片身份 + 参与量测的文本 + 版本，揉成一个文件名。"""
    try:
        stat = Path(path).stat()
        stamp = [stat.st_mtime_ns, stat.st_size]
    except OSError:
        stamp = [0, 0]
    payload = {
        "version": version,
        "path": str(path),
        "stamp": stamp,
        "texts": [str(item.get("text") or "") for item in samples],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return _digest_key(raw, digest_len=None, algo="sha256")


def load(workspace, key: str):
    """返回 (有没有缓存, 结果)。没缓存和"缓存里存的是量不出来"要分开。"""
    target = _target(workspace, key)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, None
    if payload.get("version") != VERSION:
        return False, None
    return True, payload.get("result")


def save(workspace, key: str, result) -> None:
    """原子落盘；写不进去就算了（缓存只是省时间，不该让量测失败）。"""
    target = _target(workspace, key)
    try:
        write_json_atomic(target, {"version": VERSION, "result": result},
                          indent=None, default=_plain)
    except OSError:
        return


def _target(workspace, key: str) -> Path:
    return Path(workspace).joinpath(*DIRNAME) / f"{key}.json"


def _plain(value):
    """numpy 标量转成 float；其它不认识的转字符串（宁可缓存不完整也别崩）。"""
    if hasattr(value, "item"):
        return value.item()
    return str(value)
