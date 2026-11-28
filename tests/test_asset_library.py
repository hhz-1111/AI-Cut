"""素材库找文件的测试。

不碰真 ffmpeg 的部分（按文件名索引、重名、manifest）是纯逻辑；
类型判断那几条要真造文件，因为它是靠 ffprobe 结论判断的，不看后缀。
"""

import json
import subprocess
from pathlib import Path

import pytest

from golden import clip_factory as clips
from server.domain.render.assets import (
    MEDIA_AUDIO,
    MEDIA_VIDEO,
    AssetNotFound,
    MapAssetResolver,
)
from server.infra.media import LocalLibrary, find_ffmpeg, media_kind


@pytest.fixture(scope="module")
def library(tmp_path_factory, encoder) -> LocalLibrary:
    """一个像样的素材库：一段口播原片、一段空镜素材、一条 BGM。"""
    root = tmp_path_factory.mktemp("library")
    clips.make_base(root / "ast_base_001.mp4", 30, encoder)
    clips.make_material(root / "ast_broll_778.mp4", 30, encoder)
    clips.make_bgm(root / "ast_audio_033.mp4", 30, encoder)
    (root / "readme.txt").write_text("这里放素材", encoding="utf-8")
    return LocalLibrary.scan(root)


class TestScan:
    def test_扫出所有媒体文件(self, library):
        assert library.keys() == ["ast_audio_033", "ast_base_001", "ast_broll_778"]

    def test_不认的后缀直接忽略(self, library):
        """库里可能躺着封面图、说明文件，不该因此报错。"""
        assert "readme" not in library.keys()

    def test_按文件名找得到(self, library):
        path = library.path_of("ast_broll_778")

        assert path.endswith("ast_broll_778.mp4")

    def test_大小写不敏感(self, library):
        """前端传的 id 大小写不一定对得上，不能因为这个找不到文件。"""
        assert library.path_of("AST_BROLL_778") == library.path_of("ast_broll_778")

    def test_找不到要说清是哪个素材(self, library):
        with pytest.raises(AssetNotFound) as err:
            library.path_of("ast_根本没有")

        assert "ast_根本没有" in str(err.value)
        assert "找不到" in str(err.value)

    def test_路径实际存在(self, library):
        from pathlib import Path

        assert Path(library.path_of("ast_base_001")).is_file()

    def test_文件夹不存在时说人话(self, tmp_path):
        with pytest.raises(AssetNotFound) as err:
            LocalLibrary.scan(tmp_path / "没有这个文件夹")

        assert "素材文件夹不存在" in str(err.value)

    def test_显示名用磁盘上的真名(self, tmp_path, encoder):
        """故意用大写后缀，返回的路径必须还是磁盘上那个真名，不然打不开。"""
        clips.make_material(tmp_path / "ast_big.MP4", 30, encoder)
        lib = LocalLibrary.scan(tmp_path)

        assert lib.path_of("ast_big").endswith("ast_big.MP4")
        assert lib.name_of("ast_big") == "ast_big.MP4"


class TestDuplicates:
    def test_同名不同后缀要报错(self, tmp_path, encoder):
        """替人做主猜一个，会渲染出另一段素材，而且画面看起来正常。"""
        clips.make_material(tmp_path / "clip.mp4", 30, encoder)
        clips.make_material(tmp_path / "clip.mov", 30, encoder)

        with pytest.raises(AssetNotFound) as err:
            LocalLibrary.scan(tmp_path)

        assert "重名文件" in str(err.value)


class TestManifest:
    def test_manifest_能指定映射(self, tmp_path, encoder):
        """文件名和 id 对不上时（用户重命名过素材）靠它救。"""
        clips.make_material(tmp_path / "随手起的名字.mp4", 30, encoder)
        (tmp_path / "manifest.json").write_text(
            json.dumps({"ast_broll_778": "随手起的名字.mp4"}), encoding="utf-8"
        )

        library = LocalLibrary.scan(tmp_path)

        assert library.path_of("ast_broll_778").endswith("随手起的名字.mp4")
        assert library.name_of("ast_broll_778") == "随手起的名字.mp4"

    def test_manifest_里的相对路径按库根算(self, tmp_path, encoder):
        nested = tmp_path / "分类" / "利益点"
        nested.mkdir(parents=True)
        clips.make_material(nested / "clip.mp4", 30, encoder)
        (tmp_path / "manifest.json").write_text(
            json.dumps({"ast_x": "分类/利益点/clip.mp4"}), encoding="utf-8"
        )

        from pathlib import Path

        library = LocalLibrary.scan(tmp_path)

        assert Path(library.path_of("ast_x")).is_file()

    def test_manifest_能给重名文件各起一个id(self, tmp_path, encoder):
        """两个文件夹里同名（批量导出常常是这样）时靠它分开。

        关键是**先排除 manifest 点到的文件、再扫文件名** —— 顺序反了的话，
        扫到重名当场就报错了，manifest 根本没机会生效。
        """
        first, second = tmp_path / "对着手机练习", tmp_path / "助教老师"
        first.mkdir()
        second.mkdir()
        clips.make_material(first / "10月10日.mp4", 30, encoder)
        clips.make_material(second / "10月10日.mp4", 30, encoder)
        (tmp_path / "manifest.json").write_text(
            json.dumps({"练习_1010": "对着手机练习/10月10日.mp4",
                        "助教_1010": "助教老师/10月10日.mp4"}), encoding="utf-8")

        library = LocalLibrary.scan(tmp_path)

        assert Path(library.path_of("练习_1010")).parent.name == "对着手机练习"
        assert Path(library.path_of("助教_1010")).parent.name == "助教老师"
        assert not library.has("10月10日"), "重名的键不该留下来"


class TestMediaKind:
    def test_口播原片算视频(self, tmp_path, encoder):
        """原片有画面也有人声，空镜位置用它是对的。"""
        clips.make_base(tmp_path / "base.mp4", 30, encoder)

        assert media_kind(tmp_path / "base.mp4") == MEDIA_VIDEO

    def test_纯音频文件认得出来(self, tmp_path, encoder):
        _make_audio(tmp_path / "bgm.m4a")

        assert media_kind(tmp_path / "bgm.m4a") == MEDIA_AUDIO


class TestMediaKindAndConfirm:
    def test_解析成功给出路径和类型(self, library):
        path = library.path_of("ast_broll_778")

        assert Path(path).is_file()
        assert media_kind(path) == MEDIA_VIDEO

    def test_文件被删了就找不到了(self, tmp_path, encoder):
        """素材库是扫盘建的，文件后来被删掉，解析这一步就该报"不在了"。"""
        clips.make_material(tmp_path / "gone.mp4", 30, encoder)
        library = LocalLibrary.scan(tmp_path)
        (tmp_path / "gone.mp4").unlink()

        assert library.has("gone")
        with pytest.raises(Exception) as err:
            confirm_kind(library.path_of("gone"), MEDIA_VIDEO)

        assert "找不到" in str(err.value) or "不在了" in str(err.value)

    def test_类型不对要拦住(self, tmp_path):
        """空镜位置上放了一条音频，必须拦下来 —— 不然渲染到一半才炸。"""
        _make_audio(tmp_path / "ast_audio_033.m4a")
        library = LocalLibrary.scan(tmp_path)

        with pytest.raises(ValueError) as err:
            confirm_kind(library.path_of("ast_audio_033"), MEDIA_VIDEO)

        assert "要用视频" in str(err.value)
        assert "这个文件是音频" in str(err.value)

    def test_按_id_给的解析器也能用(self, tmp_path, encoder):
        material = clips.make_material(tmp_path / "m.mp4", 30, encoder)
        resolver = MapAssetResolver(paths={"ast_1": str(material)},
                                   names={"ast_1": "利益点空镜"})

        assert confirm_kind(resolver.path_of("ast_1"), MEDIA_VIDEO) == MEDIA_VIDEO
        assert resolver.name_of("ast_1") == "利益点空镜"

    def test_按_id_给但没给全要说人话(self):
        with pytest.raises(AssetNotFound) as err:
            MapAssetResolver(paths={}, names={"ast_9": "第 3 个空镜"}).path_of("ast_9")

        assert "第 3 个空镜" in str(err.value)

    def test_素材库保证文件存在而按_id_给的不保证(self, library):
        """转换器按这个决定要不要自己再查一遍文件系统。"""
        assert library.guarantees_existence() is True
        assert MapAssetResolver(paths={}).guarantees_existence() is False
        assert MapAssetResolver(paths={}, verified=True).guarantees_existence() is True


def confirm_kind(path, kind: str) -> str:
    """确认这个文件确实是想要的类型。探测和转换之间的一道交叉检查。"""
    target = Path(path)
    if not target.is_file():
        raise AssetNotFound(f"素材的文件不在了：{path}")

    actual = media_kind(target)
    if actual != kind:
        wanted = "视频" if kind == MEDIA_VIDEO else "音频"
        got = "视频" if actual == MEDIA_VIDEO else "音频"
        raise ValueError(f"要用{wanted}，但这个文件是{got}：{path}")
    return actual


def _make_audio(target) -> None:
    """造一条纯音频文件。clip_factory 只造视频，这里直接用 ffmpeg 造。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=1:sample_rate=44100",
               "-c:a", "aac", "-b:a", "128k", str(target)]
    subprocess.run(command, capture_output=True, check=True)
