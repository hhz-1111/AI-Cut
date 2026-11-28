"""JSON 文件读写：读缓存/清单时坏文件回默认值；写用临时文件替换，避免半截 JSON。

为什么单独一个模块：这类读写散在十几个 infra 文件里，各写一份 `_read/_write`，
连"临时文件后缀"都不一样；以后加 fsync/权限/编码处理会漏改。这里只做文件系统的事，
不关心业务字段。
"""

import json
from pathlib import Path


def read_json(path):
    """直接读 JSON；文件不存在或内容坏了都抛（交给调用方判断，语义和裸 json.loads 一致）。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_json_or(path, default):
    """读 JSON；不存在/读不了/内容坏了都回 default（缓存类文件用这个）。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _unlink_quietly(path: Path) -> None:
    if not path.exists():
        return
    try:
        path.unlink()
    except OSError:
        pass


def write_json_atomic(path, data, *, indent=2, default=None) -> None:
    """先写同目录临时文件再替换；写失败也会清掉临时文件。"""
    target = Path(path)
    temp = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=indent, default=default),
                        encoding="utf-8")
        temp.replace(target)
    finally:
        _unlink_quietly(temp)
