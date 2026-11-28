"""转换器遇到"渲染器还不支持"的设置时怎么办。

一条原则：**能悄悄做错的就报错拦住，只是暂时缺失的就提醒**。
这个文件就是守这条原则的 —— 别人加新功能时，容易把"拦住"改成"忽略"。

用例用假探测（见 tests/golden/timeline_fixture.py），不跑 ffmpeg。
"""

import pytest

from golden.timeline_fixture import convert as _convert, timeline as _timeline
from server.domain.render.rules import TimelineToPlanError


class TestMustStop:
    """这几条必须拦住 —— 忽略掉会做出一个"看起来正常但错了"的成片。"""

    def test_变速要拦住(self, tmp_path):
        """忽略变速 = 画面时长错，而且看起来"正常"，最难查。"""
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll", "speed": 1.5}, "fit": {}},
        ])
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "变速" in str(err.value)

    def test_画中画要拦住(self, tmp_path):
        """用户已定案：空镜是完全替换，不做画中画。"""
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "split_screen"}},
        ])
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "split_screen" in str(err.value)

    def test_不认识的适配方式要拦住(self, tmp_path):
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "随便编的"}},
        ])
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "随便编的" in str(err.value)

    def test_关掉源片画面要拦住(self, tmp_path):
        """只要声音不要画面 —— 渲染器只会"切一段再贴回去"，做不了。"""
        project = _timeline(base={"asset_id": "ast_base", "video_enabled": False})
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "源片画面" in str(err.value)

    def test_单独配音一期不支持要拦住(self, tmp_path):
        project = _timeline(audio_tracks=[
            {"id": "vo_1", "kind": "vo", "asset_id": "ast_bgm",
             "start_frame": 0, "end_frame": 600},
        ])
        with pytest.raises(TimelineToPlanError) as err:
            _convert(project, tmp_path)

        assert "单独配音" in str(err.value)


class TestWarnOnly:
    """这几条只是暂时没做，出片不受影响，提醒一句就够。"""

    def test_转场只提醒不拦(self, tmp_path, capsys):
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {},
             "transition_in": {"type": "fade", "frames": 8}},
        ])
        result = _convert(project, tmp_path)

        assert result.plan.brolls[0].id == "br_1"
        assert "转场" in capsys.readouterr().out

    def test_贴图只提醒不拦(self, tmp_path, capsys):
        project = _timeline(image_overlays=[{"id": "logo", "asset_id": "ast_logo"}])
        result = _convert(project, tmp_path)

        assert "贴图" in capsys.readouterr().out
        assert result.plan.base.frame_count == 600

    def test_取景微调只提醒不拦(self, tmp_path, capsys):
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"},
             "fit": {"mode": "cover_crop", "offset": {"x": 0.2, "y": 0.0}}},
        ])
        _convert(project, tmp_path)

        assert "取景微调" in capsys.readouterr().out

    def test_分段音量只提醒不拦(self, tmp_path, capsys):
        project = _timeline(audio_tracks=[
            {"id": "bgm_1", "kind": "bgm", "asset_id": "ast_bgm",
             "start_frame": 0, "end_frame": 600,
             "segments": [{"start_frame": 0, "end_frame": 300, "gain_db": -20.0}]},
        ])
        _convert(project, tmp_path)

        assert "分段音量" in capsys.readouterr().out

    def test_bgm_循环会真展开_不再提醒(self, tmp_path, capsys):
        """循环已经在 plan 层展开成多段真渲染，不再有「循环没生效」那条提醒。

        这条同时守展开本身：素材 3 秒、区间 20 秒，必须切成首尾相接的多段。
        """
        from golden.timeline_fixture import DETAILS, FakeProbe
        from server.domain.render.assets import MediaDetails

        project = _timeline(audio_tracks=[
            {"id": "bgm_1", "kind": "bgm", "asset_id": "ast_bgm",
             "start_frame": 0, "end_frame": 600, "loop": True},
        ])
        probe = FakeProbe({**DETAILS, "ast_bgm": MediaDetails(
            width=0, height=0, frame_count=90, has_audio=True, has_video=False, fps="30")})
        result = _convert(project, tmp_path, probe=probe)

        starts = [bgm.start_frame for bgm in result.plan.bgms]
        assert len(starts) > 1, "短素材循环必须展开成多段"
        assert starts == sorted(starts) and starts[0] == 0
        assert "循环" not in capsys.readouterr().out, "循环已经真渲染，不该再提醒"

    def test_字幕样式覆盖只提醒不拦(self, tmp_path, capsys):
        project = _timeline(subtitles={
            "enabled": True,
            "style_override": {"size": 96},
            "lines": [{"id": "s", "start_frame": 0, "end_frame": 60, "text": "你好"}],
        })
        _convert(project, tmp_path)

        assert "字幕样式" in capsys.readouterr().out


class TestQuiet:
    def test_没有不支持的东西就不打印(self, tmp_path, capsys):
        """干净的工程不该刷一堆提醒出来 —— 提醒太多就没人看了。"""
        project = _timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {"mode": "cover_crop"}},
        ], audio_tracks=[])
        _convert(project, tmp_path)

        assert capsys.readouterr().out == ""
