"""本机文件夹浏览：给导出弹窗的"选择文件夹"用。

为什么不用 Windows 系统对话框：它是独立窗口，会跑到浏览器后面（用户看不见），
而且界面语言跟着系统走（装的是英文系统就全是英文）。这里只返回目录列表，
前端用中文界面自己画，永远在页面最上层。
"""

from pathlib import Path

#: 这些是系统目录，列出来只会干扰，不显示。
SKIP_NAMES = {"System Volume Information", "$RECYCLE.BIN", "Recovery"}


class FolderBrowseError(ValueError):
    """这个文件夹列不出来。消息直接给人看。"""


def list_folder(path: str = "") -> dict:
    """列一个文件夹的子目录；path 为空时给"电脑/常用位置"入口。"""
    if not str(path or "").strip():
        return {"path": "", "parent": None, "roots": _roots(), "items": []}

    target = _resolved(path)
    if not target.is_dir():
        raise FolderBrowseError(f"这个文件夹不存在：{path}")
    items = _subfolders(target)
    parent = str(target.parent) if target.parent != target else None
    return {"path": str(target), "parent": parent, "roots": [], "items": items}


def _resolved(path: str) -> Path:
    try:
        return Path(path).expanduser().resolve()
    except (OSError, RuntimeError) as exc:
        raise FolderBrowseError(f"路径不对：{path}") from exc


def _subfolders(target: Path) -> list[dict]:
    try:
        entries = sorted(target.iterdir(), key=lambda item: item.name.lower())
    except PermissionError as exc:
        raise FolderBrowseError(f"没有权限读这个文件夹：{target}") from exc
    except OSError as exc:
        raise FolderBrowseError(f"这个文件夹读不出来：{target}") from exc

    items: list[dict] = []
    for entry in entries:
        if entry.name in SKIP_NAMES or entry.name.startswith("$"):
            continue
        try:
            if entry.is_dir():
                items.append({"name": entry.name, "path": str(entry)})
        except OSError:
            # 没权限判断/坏链接：跳过这一条，不因为一个目录列不出来整个页面失败
            continue
    return items


def _roots() -> list[dict]:
    """电脑上的盘 + 几个常用位置（桌面/下载/文档），比系统对话框更直接。"""
    roots: list[dict] = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        drive = Path(f"{letter}:\\")
        if drive.exists():
            roots.append({"name": f"本地磁盘 ({letter}:)", "path": str(drive)})
    home = Path.home()
    shortcuts = (("桌面", home / "Desktop"), ("下载", home / "Downloads"),
                 ("文档", home / "Documents"), ("用户目录", home))
    for label, target in shortcuts:
        if target.is_dir():
            roots.append({"name": f"{label}（{target}）", "path": str(target)})
    return roots
