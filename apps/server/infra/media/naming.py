"""上传文件的落盘命名：文件名洗干净，重名自动加编号。

只处理"磁盘上一个文件叫什么"，跟素材库的业务规则无关，所以放 infra。
"""

import re
from pathlib import Path

# Windows 不认这些字符，还会把结尾的点和空格吃掉 —— 留下来会得到一个名字对不上的文件
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(filename: str) -> str:
    """只留文件名本身：去掉客户端带过来的路径和系统不认的字符。"""
    name = Path(str(filename or "")).name
    name = _UNSAFE.sub("_", name).strip(" .")
    return name or "upload.mp4"


def free_path(folder: Path, filename: str) -> Path:
    """同一个目录里重名就加 (2)、(3)…，不覆盖用户已有的文件。"""
    folder = Path(folder)
    stem, suffix = Path(filename).stem, Path(filename).suffix
    target = folder / filename
    index = 2
    while target.exists():
        target = folder / f"{stem} ({index}){suffix}"
        index += 1
    return target
