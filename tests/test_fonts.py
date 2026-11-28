"""字体准备 + 字体登记表。

盯的是四件事：
  1. 字体真的被拷进工作目录（否则 libass 退回系统字体，字就不像了，而且**不报错**）
  2. 返回的目录名必须是相对路径（绝对路径会被 ffmpeg 滤镜解析器吃掉）
  3. 没有字体时安静返回空串，不能炸
  4. **登记表里的内部名和字体文件里的真名必须对得上** ——
     对不上的话 libass 匹配不到，会安静地退回系统字体（最容易悄悄坏的地方）

第 4 条是重点：用户填的是"特黑体"这种好认的名字，
libass 认的却是 "Source Han Sans CN Heavy"，中间那层映射错了不会报错。
"""

import errno
import struct
from pathlib import Path

import pytest

from server.domain.subtitle import (
    TEHEI_INTERNAL,
    available_fonts,
    resolve_font,
    selectable_fonts,
)
from server.domain.subtitle.fonts import DEFAULT_FONT, match_from_jianying
from server.infra.render import fonts as fonts_module
from server.infra.render.fonts import (
    BUNDLED_FONT,
    FONTS_SUBDIR,
    LocalFontProvider,
    prepare_fonts,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS_FONTS = REPO_ROOT / "assets" / "fonts"
FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")


def _make_font_dir(folder: Path, name: str = "Fake.ttf") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"\x00\x01\x00\x00fake")
    return folder


def _font_families(path: Path) -> set[str]:
    """读 OpenType 的 name 表，拿字体家族名。

    不用 fontTools —— 项目依赖是空的（AGENTS.md：加依赖前先问），
    而这里只要认 name 表里 ID 1（家族名）和 ID 4（全名）。
    """
    data = path.read_bytes()
    num_tables = struct.unpack(">H", data[4:6])[0]
    name_offset = None
    for i in range(num_tables):
        entry = 12 + i * 16
        if data[entry:entry + 4] == b"name":
            name_offset = struct.unpack(">I", data[entry + 8:entry + 12])[0]
    if name_offset is None:
        raise AssertionError(f"{path.name} 里没有 name 表，不是有效字体")

    _, count, strings = struct.unpack(">HHH", data[name_offset:name_offset + 6])
    found = set()
    for i in range(count):
        rec = name_offset + 6 + i * 12
        _, _eid, _lid, name_id, length, offset = struct.unpack(
            ">HHHHHH", data[rec:rec + 12])
        if name_id not in (1, 4):
            continue
        raw = data[name_offset + strings + offset:
                   name_offset + strings + offset + length]
        found.add(raw.decode("utf-16-be", "replace"))
    return found


class TestPrepareFonts:
    def test_字体拷进工作目录(self, tmp_path):
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()

        result = prepare_fonts(workdir, source)

        assert result == FONTS_SUBDIR
        assert (workdir / FONTS_SUBDIR / "Fake.ttf").is_file()

    def test_返回的是相对目录名不是绝对路径(self, tmp_path):
        """绝对路径里的盘符冒号和反斜杠会让 ffmpeg 滤镜解析失败。"""
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()

        result = prepare_fonts(workdir, source)

        assert result is not None
        assert ":" not in result and "\\" not in result and "/" not in result

    def test_多款字体一起拷(self, tmp_path):
        source = tmp_path / "assets"
        source.mkdir()
        (source / "A.otf").write_bytes(b"a")
        (source / "B.ttf").write_bytes(b"b")
        workdir = tmp_path / "work"
        workdir.mkdir()

        prepare_fonts(workdir, source)

        assert (workdir / FONTS_SUBDIR / "A.otf").is_file()
        assert (workdir / FONTS_SUBDIR / "B.ttf").is_file()

    def test_非字体文件不拷(self, tmp_path):
        source = _make_font_dir(tmp_path / "assets")
        (source / "readme.txt").write_text("别拷我")
        workdir = tmp_path / "work"
        workdir.mkdir()

        prepare_fonts(workdir, source)

        assert not (workdir / FONTS_SUBDIR / "readme.txt").exists()

    def test_目录不存在返回_None(self, tmp_path):
        workdir = tmp_path / "work"
        workdir.mkdir()
        assert prepare_fonts(workdir, tmp_path / "没有这个目录") is None

    def test_没给目录返回_None(self, tmp_path):
        workdir = tmp_path / "work"
        workdir.mkdir()
        assert prepare_fonts(workdir, None) is None

    def test_目录里没有字体返回_None(self, tmp_path):
        source = tmp_path / "assets"
        source.mkdir()
        workdir = tmp_path / "work"
        workdir.mkdir()
        assert prepare_fonts(workdir, source) is None


class TestFontsStorage:
    """字体别再复制一屋子：同盘硬链接，跨盘才复制。

    以前每次出片 / 分段渲染都把 15 个字体（约 140MB）整包复制，
    盘上实测曾同时躺着 90+ 份（见 docs/HANDOFF_2026-11.md §9.1）。
    """

    def test_同盘用硬链接(self, tmp_path):
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()

        prepare_fonts(workdir, source)

        src = source / "Fake.ttf"
        dst = workdir / FONTS_SUBDIR / "Fake.ttf"
        assert dst.stat().st_ino == src.stat().st_ino, "同一块盘上应该硬链接，不该复制"

    def test_重复准备不炸(self, tmp_path):
        """重渲同一个工程会再准备一次，目标已存在时必须能覆盖。"""
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()

        prepare_fonts(workdir, source)
        assert prepare_fonts(workdir, source) == FONTS_SUBDIR

        assert len(list((workdir / FONTS_SUBDIR).iterdir())) == 1

    def test_跨盘退回复制(self, tmp_path, monkeypatch):
        """工程在另一个盘时硬链接必失败（EXDEV），必须安静退回复制。"""

        def 不支持硬链接(*_args, **_kwargs):
            raise OSError(errno.EXDEV, "跨盘")

        monkeypatch.setattr(fonts_module.os, "link", 不支持硬链接)
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()

        prepare_fonts(workdir, source)

        src = source / "Fake.ttf"
        dst = workdir / FONTS_SUBDIR / "Fake.ttf"
        assert dst.read_bytes() == src.read_bytes()
        assert dst.stat().st_ino != src.stat().st_ino

    def test_只读目标也能覆盖(self, tmp_path):
        """团队拷进来的字体可能带只读属性，重渲时不能因为删不掉就炸。"""
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()
        prepare_fonts(workdir, source)

        target = workdir / FONTS_SUBDIR / "Fake.ttf"
        target.chmod(0o444)
        assert prepare_fonts(workdir, source) == FONTS_SUBDIR
        assert target.is_file()


class TestLocalFontProvider:
    def test_接口要求的形式(self, tmp_path):
        """转换器只认 FontProvider 接口，这个方法必须存在且给字符串。"""
        source = _make_font_dir(tmp_path / "assets")
        workdir = tmp_path / "work"
        workdir.mkdir()

        result = LocalFontProvider(source).prepare(workdir)

        assert isinstance(result, str)
        assert result == FONTS_SUBDIR

    def test_没有字体给空串不炸(self, tmp_path):
        workdir = tmp_path / "work"
        workdir.mkdir()
        assert LocalFontProvider(tmp_path / "空").prepare(workdir) == ""


class TestFontRegistry:
    def test_默认字体是好认的名字(self):
        assert DEFAULT_FONT == "特黑体"

    def test_特黑体翻成字体文件里的真名(self):
        assert resolve_font("特黑体") == TEHEI_INTERNAL

    def test_给内部名也放行(self):
        """老时间轴 JSON 和测试里写的就是内部名，不能因为加了登记表就失效。"""
        assert resolve_font("Source Han Sans CN Heavy") == "Source Han Sans CN Heavy"

    def test_空名字退回默认(self):
        assert resolve_font("") == TEHEI_INTERNAL
        assert resolve_font(None) == TEHEI_INTERNAL

    def test_OPPO五档各自用各自的内部名(self):
        """2026-11-11 放开：选哪个字重就渲哪个，不再统一落到 H。"""
        expected = {
            "OPPO Sans L": "OPPOSans L",
            "OPPO Sans R": "OPPOSans R",
            "OPPO Sans M": "OPPOSans M",
            "OPPO Sans B": "OPPOSans B",
            "OPPO Sans H": "OPPOSans H",
        }

        for label, internal in expected.items():
            assert resolve_font(label) == internal

    def test_界面只列团队字体(self):
        """字由那批是商用授权、团队以后不用了，不能出现在下拉里。"""
        labels = [f.label for f in selectable_fonts()]

        assert labels[:2] == ["特黑体", "思源黑体"]
        assert labels[2:] == ["OPPO Sans L", "OPPO Sans R", "OPPO Sans M",
                              "OPPO Sans B", "OPPO Sans H"]
        assert not any(label.startswith("字由") for label in labels)

    def test_字由字体还留在登记表里给老工程用(self):
        labels = [f.label for f in available_fonts()]

        assert any(label.startswith("字由") for label in labels)
        assert len(available_fonts()) > len(selectable_fonts())

    def test_思源黑体改名后老名字还能解析(self):
        """老工程时间轴里存的是「思源黑体 Bold」，改 label 不能让它变成系统字体。"""
        expect = "Source Han Sans CN Bold"
        assert resolve_font("思源黑体") == expect
        assert resolve_font("思源黑体 Bold") == expect

    def test_剪映名按出现位置认字体(self):
        """「特黑体-思源黑体1号」是特黑体，别被后面出现的思源抢走。"""
        assert match_from_jianying("特黑体-思源黑体1号") == TEHEI_INTERNAL
        assert match_from_jianying("剪映-思源黑体") == "Source Han Sans CN Bold"
        assert match_from_jianying("思源黑体 Bold 加粗版") == "Source Han Sans CN Bold"


class TestBundledFonts:
    """仓库自带的字体。它们出问题的话出片会静默退回系统字体。"""

    def test_特黑体在仓库里(self):
        path = ASSETS_FONTS / BUNDLED_FONT
        assert path.is_file(), f"缺字体文件：{path}（剪映'特黑体'的真身）"
        assert path.stat().st_size > 1_000_000, "字体文件太小，八成是没拷全"

    def test_特黑体的内部名和登记表一致(self):
        """对不上的话 libass 匹配不到，会安静地退回系统字体。"""
        families = _font_families(ASSETS_FONTS / BUNDLED_FONT)
        assert TEHEI_INTERNAL in families, (
            f"登记表写的是 {TEHEI_INTERNAL!r}，字体文件里是 {sorted(families)}"
        )

    def test_团队放的每个字体都能按内部名找到(self):
        """登记表里写的内部名，必须在 assets/fonts 里真有一个文件对得上。

        少一个的话，用户在下拉里选到它，出片时会静默换成系统字体。

        要**递归扫**：字体按来源分了子目录（`HelloFont/` 之类）。
        """
        present = set()
        for path in ASSETS_FONTS.rglob("*"):
            if path.is_file() and path.suffix.lower() in FONT_SUFFIXES:
                present |= _font_families(path)

        missing = [f.internal for f in available_fonts()
                   if (ASSETS_FONTS / f.file).is_file() and f.internal not in present]
        assert not missing, f"这些字体在 assets/fonts 里找不到：{missing}"

    def test_字由那批的内部名和文件名不一致(self):
        """LieJinTi / DaZiBao 的文件名少个 o，内部名是 HelloFont。

        libass 按内部名找字，所以登记表必须写内部名。
        这条盯着"别照着文件名抄"。
        """
        if not (ASSETS_FONTS / "HelloFont").is_dir():
            pytest.skip("纯净仓库不含字由商用字体")
        by_file = {}
        for path in (ASSETS_FONTS / "HelloFont").rglob("*"):
            if path.is_file() and path.suffix.lower() in FONT_SUFFIXES:
                by_file[path.name] = _font_families(path)

        mismatched = [name for name, families in by_file.items()
                      if not any(f.startswith("HelloFont ID") for f in families)]
        assert not mismatched, f"这些字由字体的内部名不是 HelloFont ID 开头：{mismatched}"
        assert any("Hellofont" in name for name in by_file), (
            "LieJinTi/DaZiBao 的文件名本该是 Hellofont（少个 o），"
            "如果已经改名，这条测试和 README 都要同步"
        )

    def test_只拷贝字体文件不拷贝别的(self, tmp_path):
        """assets/fonts 里可能混进 README 之类，别一起拷进渲染目录。"""
        workdir = tmp_path / "work"
        workdir.mkdir()
        result = prepare_fonts(workdir, ASSETS_FONTS)
        if result is None:
            pytest.skip("assets/fonts 里没有字体")
        copied = {p.suffix.lower() for p in (workdir / result).iterdir()}
        assert copied <= set(FONT_SUFFIXES)
        assert copied, "一个字体都没拷过去"

    def test_子目录里的字体要平铺拷过去(self, tmp_path):
        """libass 的 fontsdir 只看一层，所以子目录里的必须拉平。"""
        workdir = tmp_path / "work"
        workdir.mkdir()
        result = prepare_fonts(workdir, ASSETS_FONTS)
        if result is None:
            pytest.skip("assets/fonts 里没有字体")
        flat = [p.name for p in (workdir / result).iterdir()]
        assert not any(p.is_dir() for p in (workdir / result).iterdir())
        if any(path.parent != ASSETS_FONTS for path in ASSETS_FONTS.rglob("*")
               if path.is_file() and path.suffix.lower() in FONT_SUFFIXES):
            assert any("__" in name for name in flat), flat
