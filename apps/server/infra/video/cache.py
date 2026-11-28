"""带版本的 JSON 缓存。

AI 的结果都贵（要花钱、还慢），所以一律落盘复用。两个使用者（素材画像、口播文案）
要的是同一件事：一份带版本号的 JSON，能原子地读进来、写出去。

版本对不上就整个作废 —— 提示词一改，老结果就不能再用，否则会拿着过期的描述去配镜。

原子写：先写临时文件再替换。跑到一半被打断不会留下半截 JSON，
而半截 JSON 会让下一次跑直接崩在 json.loads 上。
"""

import json
from pathlib import Path
from ..project.json_io import write_json_atomic


def load(path, version: str, build):
    """读缓存。没有文件、版本不对、或者 JSON 坏了 → 空字典。

    build 负责把一条 JSON 还原成调用方要的类型（两边存的类型不一样）。
    """
    target = Path(path)
    if not target.is_file():
        return {}

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # 缓存只是省时间：写到一半断电/被外部改坏时当没缓存，别让整条任务炸。
        return {}
    if str(raw.get("version", "")) != version:
        return {}
    return {key: build(item) for key, item in (raw.get("items") or {}).items()}


def save(path, version: str, items: dict, dump=None) -> None:
    """原子落盘。dump 缺省表示值本身就能直接进 JSON。"""
    target = Path(path)
    payload = {
        "version": version,
        "items": {key: (dump(value) if dump else value) for key, value in items.items()},
    }
    write_json_atomic(target, payload)
