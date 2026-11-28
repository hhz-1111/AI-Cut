"""把渲染好的成片交付到用户选的文件夹。

和「渲染」分开：渲染只负责把画面拼出来（domain/render/service），
这里只管文件落哪、叫什么、重名了怎么办（infra 的事）。

规则：
  · 成片永远先在工程目录里留一份（/output 播放和下载都靠它，不能动）
  · 用户指定了文件夹就再**复制**一份过去。不用硬链接：工程目录里固定叫
    output.mp4、下面一次渲染会原地覆盖它，硬链接会让上次导出的文件跟着变。
  · 重名不覆盖，自动加 (2)、(3)…（跟素材上传同一个规则）
"""

import shutil
from pathlib import Path

from .naming import free_path, safe_filename


class ExportError(RuntimeError):
    """导出到目标文件夹失败。消息要说人话。"""


def deliver(source: Path, folder, filename: str) -> dict:
    """把 source 放到 folder/filename，返回 {path, folder, filename, renamed}。"""
    source = Path(source)
    if not source.is_file():
        raise ExportError(f"成片文件不在了：{source}")

    target_folder = _folder(folder)
    name = _filename(filename)
    target = target_folder / name
    renamed = False
    if target.exists():
        target = free_path(target_folder, name)
        renamed = True

    try:
        _copy(source, target)
    except OSError as exc:
        raise ExportError(_human_error(target_folder, exc)) from exc

    return {"path": str(target), "folder": str(target_folder),
            "filename": target.name, "renamed": renamed}


def _folder(folder) -> Path:
    """导出文件夹：必须是绝对路径，不存在就建，是文件就报清楚。"""
    if not str(folder or "").strip():
        raise ExportError("导出文件夹不能是空的")
    target = Path(str(folder)).expanduser()
    if not target.is_absolute():
        raise ExportError(f"导出文件夹要写绝对路径（比如 D:\\成片），收到 {folder}")
    if target.exists() and not target.is_dir():
        raise ExportError(f"导出位置「{target}」是一个文件，不是文件夹，请换一个")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ExportError(_human_error(target, exc)) from exc
    return target


def _filename(filename: str) -> str:
    """用户起的名字：洗干净 + 保证 .mp4 后缀。"""
    name = safe_filename(filename or "成片.mp4")
    if Path(name).suffix.lower() != ".mp4":
        name = f"{name}.mp4"
    return name


def _copy(source: Path, target: Path) -> None:
    """复制而不是硬链接：工程目录里的 output.mp4 会被下一次渲染原地覆盖，
    硬链接会让上次导出的文件跟着变（实测踩过）。"""
    shutil.copyfile(source, target)


def _human_error(folder: Path, exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return f"导出失败：没有权限往「{folder}」写文件，换一个文件夹或检查权限"
    return f"导出失败：写不进「{folder}」（{exc.strerror or exc}）"
