"""转换器的测试：时间轴 → 施工单。

用假探测（见 tests/golden/timeline_fixture.py），不跑 ffmpeg —— 转换规则是纯逻辑，
这样测又快又准。真正"像素对不对"由 tests/test_render_golden.py 守。

用例按"用户会怎么用错"来组织，不是按函数组织。
"渲染器还不支持怎么办"另开一个文件：tests/test_unsupported_settings.py。
"""

import pytest

from golden.timeline_fixture import (
    BASE,
    BGM,
    DETAILS,
    MATERIAL,
    FakeProbe,
    convert as _convert,
    make_resolver as _resolver,
    timeline as _timeline,
)
from server.domain.render.assets import AssetWrongKind, MediaDetails
from server.domain.render.rules import TimelineToPlanError


class TestBasic:
    def test_画布用时间轴里的尺寸(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert (result.plan.canvas.width, result.plan.canvas.height) == (720, 1280)
        assert result.plan.canvas.background == "#101010"

    def test_帧率原样带过去(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.plan.fps == 30

    def test_总时长不变(self, tmp_path):
        """覆盖式剪辑的前提：成片帧数 == 时间轴帧数。这是最要紧的一条。"""
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.plan.base.frame_count == 600

    def test_源片起点带过去(self, tmp_path):
        """模式 A 的成片从第 630 帧起，这个不能丢。"""
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.plan.base.start_frame == 630

    def test_响度设置带过去(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.plan.base.loudness_target == -16.0
        assert result.plan.base.loudness_peak == -2.0

    def test_没有_out_frame_就用时长推算(self, tmp_path):
        project = _timeline(base={"asset_id": "ast_base", "in_frame": 100})
        result = _convert(project, tmp_path=tmp_path)

        assert result.plan.base.frame_count == 600
        assert result.plan.base.start_frame == 100


class TestAssets:
    def test_素材宽高帧数来自探测(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)
        material = result.plan.materials["ast_broll@30"]

        assert (material.width, material.height) == (1080, 1920)
        assert material.available_frames == 120

    def test_素材入点带过去(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.plan.materials["ast_broll@30"].start_frame == 30

    def test_输入下标从0连续(self, tmp_path):
        """渲染器只认第几个输入，下标断了 filters 会拼不出来。"""
        result = _convert(_timeline(), tmp_path=tmp_path)
        indexes = sorted([result.plan.base.source_index]
                         + [m.source_index for m in result.plan.materials.values()]
                         + [b.source_index for b in result.plan.bgms])

        assert indexes == [0, 1, 2]

    def test_同一个素材用两次只占一个输入(self, tmp_path):
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "cover_crop"}},
            {"id": "br_2", "start_frame": 300, "end_frame": 400,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "cover_crop"}},
        ])
        result = _convert(project, tmp_path=tmp_path)

        assert len(result.plan.materials) == 1
        assert result.plan.brolls[0].material_id == result.plan.brolls[1].material_id == "ast_broll@0"
        assert result.plan.materials["ast_broll@0"].source_index == 1

    def test_同一素材不同入点各占一条素材和一条输入(self, tmp_path):
        """按 asset_id 建表时后一条会把前一条的入点覆盖掉（用户会看到画面错位）。"""
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll", "src_in_frame": 0},
             "fit": {"mode": "cover_crop"}},
            {"id": "br_2", "start_frame": 300, "end_frame": 360,
             "asset": {"asset_id": "ast_broll", "src_in_frame": 45},
             "fit": {"mode": "cover_crop"}},
        ])
        result = _convert(project, tmp_path=tmp_path)

        assert sorted(result.plan.materials) == ["ast_broll@0", "ast_broll@45"]
        assert [b.material_id for b in result.plan.brolls] == ["ast_broll@0", "ast_broll@45"]
        assert result.plan.materials["ast_broll@0"].start_frame == 0
        assert result.plan.materials["ast_broll@45"].start_frame == 45
        first, second = (m.source_index for m in result.plan.materials.values())
        assert first != second
        assert result.asset_paths["ast_broll@0"] == result.asset_paths["ast_broll@45"] == MATERIAL

    def test_29点97素材帧率不崩(self, tmp_path):
        """探测给的是 "30000/1001"，直接 float() 会 ValueError（NTSC 素材出不了片）。"""
        details = dict(DETAILS)
        details["ast_broll"] = MediaDetails(width=1080, height=1920, frame_count=120,
                                            has_audio=False, has_video=True,
                                            fps="30000/1001")
        result = _convert(_timeline(), tmp_path=tmp_path, probe=FakeProbe(details))

        material = result.plan.materials["ast_broll@30"]
        assert abs(material.fps - 30000 / 1001) < 1e-6

    def test_空镜按开始时间排好序(self, tmp_path):
        """时间轴上顺序可能是乱的，滤镜链必须按时间先后叠。"""
        project = _timeline(brolls=[
            {"id": "br_晚", "start_frame": 300, "end_frame": 400,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "cover_crop"}},
            {"id": "br_早", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "cover_crop"}},
        ])
        result = _convert(project, tmp_path=tmp_path)

        assert [b.id for b in result.plan.brolls] == ["br_早", "br_晚"]

    def test_没挂素材要说清是第几个空镜(self, tmp_path):
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {}},
            {"id": "br_2", "start_frame": 300, "end_frame": 400, "asset": {}, "fit": {}},
        ])
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "第 2 个空镜" in str(err.value)
        assert "还没选素材" in str(err.value)

    def test_素材库里没有这个人要说人话(self, tmp_path):
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_没有"}, "fit": {}},
        ])
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "ast_没有" in str(err.value)
        assert "找不到" in str(err.value)

    def test_空镜位置上放了纯音频要拦住(self, tmp_path):
        """拖到渲染时才炸的话，用户已经等了几分钟，报错还看不懂。"""
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_音频当视频用"}, "fit": {}},
        ])
        with pytest.raises(AssetWrongKind) as err:
            _convert(project, tmp_path)

        assert "没有视频" in str(err.value)

    def test_带音轨的视频可以当_bgm(self, tmp_path):
        """真实素材库里音乐常常是 MP4，不能因为"它也是视频"就拦掉。"""
        details = dict(DETAILS)
        details["ast_music_mp4"] = MediaDetails(width=720, height=1280, frame_count=900,
                                                has_audio=True, has_video=True)
        project = _timeline(audio_tracks=[
            {"id": "bgm_1", "kind": "bgm", "asset_id": "ast_music_mp4",
             "start_frame": 0, "end_frame": 600},
        ])
        result = _convert(
            project, tmp_path,
            probe=FakeProbe(details),
            custom_resolver=_resolver(ast_music_mp4="/fake/ast_music_mp4.mp4"),
        )

        assert len(result.plan.bgms) == 1


class TestAudio:
    def test_bgm_参数带过去(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)
        bgm = result.plan.bgms[0]

        assert bgm.gain_db == -18.0
        assert bgm.fade_in_frames == 30
        assert bgm.ducking is True
        assert bgm.duck_ratio == 8.0

    def test_没有音轨就是空列表(self, tmp_path):
        result = _convert(_timeline(audio_tracks=[]), tmp_path=tmp_path)

        assert result.plan.bgms == []


class TestSubtitles:
    def test_生成_ass_文件(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.plan.subtitles is not None
        assert (tmp_path / "subtitle.ass").is_file()
        assert result.plan.subtitles.filename == "subtitle.ass"

    def test_字幕内容真的写进去了(self, tmp_path):
        _convert(_timeline(), tmp_path=tmp_path)

        text = (tmp_path / "subtitle.ass").read_text(encoding="utf-8")
        assert "今天这个价格" in text

    def test_关掉字幕就不生成(self, tmp_path):
        project = _timeline(subtitles={"enabled": False, "lines": [
            {"id": "s", "start_frame": 0, "end_frame": 60, "text": "不该出现"}]})
        result = _convert(project, tmp_path=tmp_path)

        assert result.plan.subtitles is None
        assert not (tmp_path / "subtitle.ass").exists()

    def test_一条字幕都没有就不生成(self, tmp_path):
        result = _convert(_timeline(subtitles={"enabled": True, "lines": []}),
                              tmp_path=tmp_path)

        assert result.plan.subtitles is None


class TestAssetPaths:
    """渲染器按路径表找文件。给不全，渲染时就会报"没有给出文件路径"。

    这几条是针对一个真出现过的 bug 补的：BGM 的路径要按**音轨 id** 给，
    空镜要按**施工单素材键**（asset_id@入点）给，转换器原来只给了后者。
    """

    def test_空镜按素材键给路径(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.asset_paths["ast_broll@30"] == MATERIAL

    def test_bgm_按音轨_id_给路径(self, tmp_path):
        project = _timeline(audio_tracks=[
            {"id": "bgm_这是音轨id", "kind": "bgm", "asset_id": "ast_bgm",
             "start_frame": 0, "end_frame": 600},
        ])
        result = _convert(project, tmp_path=tmp_path)

        assert result.asset_paths["bgm_这是音轨id"] == BGM

    def test_源片也在路径表里(self, tmp_path):
        result = _convert(_timeline(), tmp_path=tmp_path)

        assert result.asset_paths["ast_base"] == BASE

    def test_每个输入下标都有路径(self, tmp_path):
        """渲染器要的是一条不漏 —— 少一条就说明某个链路的路径没交出来。"""
        result = _convert(_timeline(), tmp_path=tmp_path)
        indexes = {result.plan.base.source_index}
        indexes |= {m.source_index for m in result.plan.materials.values()}
        indexes |= {b.source_index for b in result.plan.bgms}

        assert indexes == set(range(len(indexes)))
        assert len(result.asset_paths) >= len(indexes)


def _broll(start: int, end: int, src_in: int = 0, broll_id: str = "br_1") -> dict:
    return {"id": broll_id, "start_frame": start, "end_frame": end,
            "asset": {"asset_id": "ast_broll", "src_in_frame": src_in},
            "fit": {"mode": "cover_crop"}}


class TestClips:
    """有剪辑切点时，空镜/素材的坐标仍然只讲成片帧（clips 只决定源片从哪取）。"""

    def test_切点工程不改成片帧坐标(self, tmp_path):
        base = {
            "asset_id": "ast_base", "in_frame": 0, "out_frame": 600,
            "clips": [
                {"timeline_start": 0, "timeline_end": 300,
                 "source_in": 0, "source_out": 300},
                {"timeline_start": 300, "timeline_end": 480,
                 "source_in": 420, "source_out": 600},
            ]}
        project = _timeline(base=base, duration_frames=480,
                            brolls=[_broll(400, 460, src_in=45)])
        result = _convert(project, tmp_path=tmp_path)

        assert result.plan.base.frame_count == 480
        assert len(result.plan.base.clips) == 2
        assert (result.plan.brolls[0].start_frame, result.plan.brolls[0].end_frame) == (400, 460)
        assert result.plan.materials["ast_broll@45"].start_frame == 45


class TestCoverage:
    """空镜覆盖/结构问题只提醒、不阻断：老工程手动留空是合法的。"""

    def _codes(self, result) -> list[str]:
        return [warning.code for warning in result.warnings]

    def test_块和空镜一致就不提醒(self, tmp_path):
        project = _timeline(brolls=[_broll(100, 160, src_in=30)])
        result = _convert(project, tmp_path=tmp_path, blocks=[(100, 160)])

        assert not [code for code in self._codes(result) if code.startswith("BROLL_")]

    def test_少盖一截要提醒(self, tmp_path):
        project = _timeline(brolls=[_broll(100, 160)])
        result = _convert(project, tmp_path=tmp_path, blocks=[(100, 200)])

        assert "BROLL_COVERAGE_HOLE" in self._codes(result)
        assert any("露出原片画面" in warning.message for warning in result.warnings)

    def test_盖到块外面要提醒(self, tmp_path):
        project = _timeline(brolls=[_broll(100, 260)])
        result = _convert(project, tmp_path=tmp_path, blocks=[(100, 200)])

        assert "BROLL_COVERAGE_EXTRA" in self._codes(result)
        assert any("口播" in warning.message for warning in result.warnings)

    def test_一条空镜横跨两块要提醒(self, tmp_path):
        project = _timeline(brolls=[_broll(100, 260)])
        result = _convert(project, tmp_path=tmp_path, blocks=[(100, 160), (200, 260)])

        assert "BROLL_SPANS_BLOCKS" in self._codes(result)

    def test_时间轴_meta_里存的块也认(self, tmp_path):
        """apply 写回时把检测块存进 meta["broll_blocks"]，渲染这边不用额外传。"""
        project = _timeline(
            meta={"broll_blocks": [{"start_frame": 100, "end_frame": 160}]},
            brolls=[_broll(100, 150)])
        result = _convert(project, tmp_path=tmp_path)

        assert "BROLL_COVERAGE_HOLE" in self._codes(result)

    def test_重叠只提醒不拦(self, tmp_path):
        project = _timeline(brolls=[_broll(100, 160, broll_id="br_1"),
                                    _broll(150, 200, broll_id="br_2")])
        result = _convert(project, tmp_path=tmp_path)

        assert "BROLL_OVERLAP" in self._codes(result)
        assert len(result.plan.brolls) == 2

    def test_超出片长只提醒不拦(self, tmp_path):
        """转换阶段不拦（存量工程还能看），真正出片时 graph 会报人话。"""
        project = _timeline(brolls=[_broll(500, 700)])
        result = _convert(project, tmp_path=tmp_path)

        assert "BROLL_OUT_OF_VIDEO" in self._codes(result)
