"""找 ffmpeg / ffprobe 在哪。

不写死路径 —— 不同人机器上装的地方不一样，winget 升级换版本号也会变。
查找顺序：环境变量 → PATH → 常见安装位置。
"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

ENV_FFMPEG = "CUT_FFMPEG"
ENV_FFPROBE = "CUT_FFPROBE"

_IS_WINDOWS = os.name == "nt"
_EXE = ".exe" if _IS_WINDOWS else ""
class BinaryNotFound(RuntimeError):
    """找不到要用的程序。报错要说清怎么解决。"""


@dataclass(frozen=True)
class Toolchain:
    ffmpeg: Path
    ffprobe: Path

    def __str__(self) -> str:
        return f"ffmpeg={self.ffmpeg}  ffprobe={self.ffprobe}"


def find_ffmpeg() -> Path:
    return _locate("ffmpeg", ENV_FFMPEG)


def find_ffprobe() -> Path:
    return _locate("ffprobe", ENV_FFPROBE)


def find_toolchain() -> Toolchain:
    """一次找齐两个。渲染和探测基本都要用。"""
    return Toolchain(ffmpeg=find_ffmpeg(), ffprobe=find_ffprobe())


def _locate(name: str, env_key: str) -> Path:
    from_env = _from_env(env_key, name)
    if from_env:
        return from_env

    from_path = shutil.which(name)
    if from_path:
        return Path(from_path)

    from_common = _from_common_places(name)
    if from_common:
        return from_common

    raise BinaryNotFound(
        f"找不到 {name}。请先安装 FFmpeg（要带 libass 的完整版），"
        f"或者设置环境变量 {env_key} 指向 {name}{_EXE} 的位置。"
    )


def _from_env(env_key: str, name: str) -> Path | None:
    value = os.environ.get(env_key, "").strip()
    if not value:
        return None
    candidate = Path(value)
    if candidate.is_dir():
        candidate = candidate / f"{name}{_EXE}"
    if candidate.is_file():
        return candidate
    raise BinaryNotFound(f"环境变量 {env_key} 指向的 {value} 不是有效的 {name}")


def _from_common_places(name: str) -> Path | None:
    for folder in _search_folders():
        candidate = folder / f"{name}{_EXE}"
        if candidate.is_file():
            return candidate
    return None


def _search_folders() -> list[Path]:
    roots = _winget_package_roots() + _plain_roots()
    folders: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        folders.extend(_bin_folders_under(root))
    return folders


def _winget_package_roots() -> list[Path]:
    """winget 装的东西藏在 Packages 下，还带一长串哈希后缀，只能扫。"""
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return []
    packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
    if not packages.is_dir():
        return []
    return [entry for entry in packages.iterdir() if entry.is_dir()]


def _plain_roots() -> list[Path]:
    """手工解压安装的常见位置。"""
    candidates = [
        Path("C:/ffmpeg"),
        Path("D:/ffmpeg"),
        Path("/usr/local"),
        Path("/opt/homebrew"),
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ffmpeg",
    ]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Programs" / "ffmpeg")
    return candidates


def _bin_folders_under(root: Path) -> list[Path]:
    """版本号会变（ffmpeg-9.0.2-full_build），所以往下扫两层找 bin。"""
    found: list[Path] = []
    for child in _safe_iterdir(root):
        if not child.is_dir():
            continue
        bin_dir = child / "bin"
        if bin_dir.is_dir():
            found.append(bin_dir)
        found.extend(_safe_iterdir(child, only_dirs=True))
    return found


def _safe_iterdir(folder: Path, only_dirs: bool = False) -> list[Path]:
    try:
        entries = list(folder.iterdir())
    except (PermissionError, OSError):
        return []
    if only_dirs:
        return [e for e in entries if e.is_dir()]
    return entries
