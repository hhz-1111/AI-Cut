"""把字体文件准备到渲染工作目录，让 libass 能按名字找到它。

**为什么不能直接给 fontsdir 一个绝对路径**：ffmpeg 的 `ass` 滤镜参数里，
Windows 的盘符冒号会被当参数分隔符，反斜杠会被吃掉。
实测三种转义写法全失败（见 docs/ENV_VERIFIED.md §3.8 和 HANDOFF §六.7）。

所以走跟前人一样的路子：**把字体放进工作目录，滤镜里只写相对目录名**。
ffmpeg 又是在工作目录下跑的（`runner` 把 cwd 设成字幕文件所在目录），
相对路径正好解析得到。

**放字体用硬链接，不复制**：一次出片要 15 个字体、约 140MB；主成片、每个分段
`work/seg_*/work/fonts` 各来一份，盘上很快堆出几十份同样的字（实测曾同时存在 90+ 份）。
硬链接是同一份数据多一个目录项，libass 只读它，删工作目录也不影响仓库字体。
跨盘（工程在另一个盘）时硬链接必失败，退回复制，行为和以前一样。
"""

import os
import shutil
from pathlib import Path

from ...domain.render.assets import FontProvider

#: 工作目录里放字体的子目录名。滤镜里写的就是这个名字。
FONTS_SUBDIR = "fonts"

#: 项目自带的字体。剪映"特黑体"的真身 —— 思源黑体 Heavy，Apache 2.0。
BUNDLED_FONT = "SourceHanSansCN-Heavy.otf"

#: 字体文件的后缀，准备时按这个筛。
FONT_SUFFIXES = (".otf", ".ttf", ".ttc", ".otc")


def prepare_fonts(workdir: Path, source_dir: Path | None) -> str | None:
    """把字体放进工作目录，返回滤镜要用的相对目录名。

    **递归找**：字体按来源分了子目录（`HelloFont/` 之类），
    而 libass 的 fontsdir **只看一层**，所以这里把子目录里的也**平铺**过去。
    同名文件加一层父目录前缀区分，避免互相覆盖。

    没有可用字体时返回 None —— 那时 libass 会退回系统字体，
    属于"能跑但不像"，调用方自己决定要不要提醒。
    """
    if source_dir is None or not Path(source_dir).is_dir():
        return None

    root = Path(source_dir)
    fonts = [p for p in sorted(root.rglob("*"))
             if p.is_file() and p.suffix.lower() in FONT_SUFFIXES]
    if not fonts:
        return None

    target = Path(workdir) / FONTS_SUBDIR
    target.mkdir(parents=True, exist_ok=True)
    for font in fonts:
        _link_or_copy(font, target / _flat_name(font, root))
    return FONTS_SUBDIR


def _link_or_copy(source: Path, destination: Path) -> None:
    """优先硬链接，跨盘或文件系统不支持时退回复制。"""
    _remove_existing(destination)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


def _remove_existing(path: Path) -> None:
    """重渲同一个工程时目标已存在，先删掉再建。Windows 上只读文件删不掉，要摘属性。"""
    if not path.exists():
        return
    try:
        path.unlink()
    except PermissionError:
        _make_writable(path)
        path.unlink()


def _flat_name(font: Path, root: Path) -> str:
    """平铺后的文件名。在子目录里的加父目录名前缀，防止重名互相覆盖。"""
    relative = font.relative_to(root)
    if len(relative.parts) == 1:
        return font.name
    owner = relative.parts[0]
    return f"{owner}__{font.name}"


def _make_writable(path: Path) -> None:
    """把只读属性摘掉。Windows 上只读是文件属性，chmod 管不了。"""
    if not path.exists():
        return
    path.chmod(0o666)
    try:
        import stat
        path.chmod(path.stat().st_mode | stat.S_IWRITE)
    except OSError:
        pass


class LocalFontProvider(FontProvider):
    """从本地目录取字体（项目自带的 assets/fonts）。

    接口在 domain/render/assets.py。转换器只认接口，不认这个类。
    """

    def __init__(self, source_dir) -> None:
        self.source_dir = Path(source_dir) if source_dir else None

    def prepare(self, workdir) -> str:
        return prepare_fonts(Path(workdir), self.source_dir) or ""

    def advance_of(self, label: str, text: str) -> float | None:
        font = self._file_of(label)
        if font is None:
            return None
        from .font_metrics import advance_em
        value = advance_em(font, text)
        return value or None

    def _file_of(self, label: str) -> Path | None:
        from ...domain.subtitle.fonts import available_fonts
        choice = next((item for item in available_fonts() if item.label == label), None)
        if choice is None or not choice.file or self.source_dir is None:
            return None
        path = self.source_dir / choice.file
        return path if path.is_file() else None
