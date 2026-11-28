"""分段渲染的边界：半开区间 `[start, end)`、首尾相接、1 帧段、整段。

为什么单独一个文件：这些边界错了，用户看到的是"片段莫名多/少一帧、拼接处闪一下"，
从成片很难反推是哪一步错的；能在纯函数层守住的，别再靠人眼盯成片。

不跑 ffmpeg：裁剪是纯函数，帧数用施工单（假探测）验，接口只测非法范围被拒。
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import FakeProbe, make_resolver, timeline as fixture_timeline
from server.api import create_app
from server.domain.render.plan_from_timeline import plan_from_timeline
from server.domain.timeline.segment import SegmentError, crop_timeline
from server.infra.config import AppConfig

#: 空镜/字幕/音频都故意落在 100、150、200 这些段边界上，并首尾相接。
BROLLS = [
    {"id": "尾部贴左", "start_frame": 30, "end_frame": 100,
     "asset": {"asset_id": "ast_broll", "src_in_frame": 5},
     "transition_in": {"name": "fade"}, "transition_out": {"name": "slide"}},
    {"id": "接缝头", "start_frame": 100, "end_frame": 160,
     "asset": {"asset_id": "ast_broll", "src_in_frame": 5},
     "transition_in": {"name": "fade"}, "transition_out": {"name": "fade"}},
    {"id": "接缝尾", "start_frame": 160, "end_frame": 200,
     "asset": {"asset_id": "ast_broll"}},
    {"id": "头部贴右", "start_frame": 200, "end_frame": 260,
     "asset": {"asset_id": "ast_broll"}},
]
SUBTITLES = {"enabled": True, "lines": [
    {"id": "s_尾接", "start_frame": 10, "end_frame": 100, "text": "到段起点为止"},
    {"id": "s_头接", "start_frame": 100, "end_frame": 140, "text": "从段起点开始"},
    {"id": "s_跨", "start_frame": 140, "end_frame": 180, "text": "跨两段"},
]}
AUDIO_TRACKS = [
    {"id": "bgm_整段", "kind": "bgm", "asset_id": "ast_bgm",
     "start_frame": 0, "end_frame": 300},
    {"id": "bgm_接缝", "kind": "bgm", "asset_id": "ast_bgm",
     "start_frame": 100, "end_frame": 150, "fade_in_frames": 30},
]


def boundary_timeline():
    """300 帧的边界样本；换成假探测能直接出施工单，不用真素材。"""
    return fixture_timeline(
        duration_frames=300,
        base={"asset_id": "ast_base", "in_frame": 100, "out_frame": 400},
        brolls=BROLLS, subtitles=SUBTITLES, audio_tracks=AUDIO_TRACKS)


def plan_of(timeline, tmp_path) -> object:
    return plan_from_timeline(timeline, make_resolver(), FakeProbe(),
                              Path(tmp_path), announce=False).plan


def make_client(root: Path) -> TestClient:
    # 写死软编：不传 encoder 会去探测 GPU，而这些用例根本走不到真渲染
    config = AppConfig(projects_dir=root / "projects", library_dir=root / "library",
                       output_dir=root / "output")
    return TestClient(create_app(config, encoder="libx264"))


class Test半开区间:
    def test_空镜碰到段两端都不算进来(self):
        """半开区间两端都排他：终点==段起点的、起点==段终点的空镜都不能多带一帧。"""
        cut = crop_timeline(boundary_timeline(), 100, 200)

        ids = {b.id for b in cut.brolls}
        assert ids == {"接缝头", "接缝尾"}
        assert "尾部贴左" not in ids   # [30,100)：终点正好是段起点
        assert "头部贴右" not in ids   # [200,260)：起点正好是段终点

    def test_段从空镜中间开始_素材偏移且入场转场清空(self):
        """从空镜中间开始不挪 src_in_frame 会播错画面；重播入场转场会闪一下。"""
        pieces = {b.id: b for b in crop_timeline(boundary_timeline(), 80, 120).brolls}

        assert set(pieces) == {"尾部贴左", "接缝头"}
        left = pieces["尾部贴左"]           # [30,100) 与 [80,120) 求交 → [80,100)
        assert (left.start_frame, left.end_frame) == (0, 20)
        assert left.asset["src_in_frame"] == 55      # 5 + 50
        assert left.transition_in == {}              # 入场已经播过
        assert left.transition_out == {"name": "slide"}
        right = pieces["接缝头"]            # [100,160) 从段内开始，入场还在
        assert (right.start_frame, right.end_frame) == (20, 40)
        assert right.asset["src_in_frame"] == 5
        assert right.transition_in == {"name": "fade"}
        assert right.transition_out == {}            # 出场被段终点切掉

    def test_一帧段只裁出这一帧(self):
        """1 帧段是编辑器能拖到的最小段；多/少一帧，成片就多/少一帧。"""
        cut = crop_timeline(boundary_timeline(), 99, 100)

        assert cut.duration_frames == 1
        assert (cut.base["in_frame"], cut.base["out_frame"]) == (199, 200)
        assert [(b.id, b.start_frame, b.end_frame) for b in cut.brolls] == [
            ("尾部贴左", 0, 1)]
        assert [(line["id"], line["start_frame"], line["end_frame"])
                for line in cut.subtitles["lines"]] == [("s_尾接", 0, 1)]
        tracks = {track.id: track for track in cut.audio_tracks}
        assert set(tracks) == {"bgm_整段"}
        assert (tracks["bgm_整段"].start_frame,
                tracks["bgm_整段"].end_frame) == (0, 1)
        assert tracks["bgm_整段"].trim_start_frame == 99

    def test_相邻两段首尾相接_拼起来回到整段(self):
        """交界帧只能属于一段；两段空镜/字幕帧数加起来必须等于原区间。"""
        first = crop_timeline(boundary_timeline(), 100, 150)
        second = crop_timeline(boundary_timeline(), 150, 200)

        assert first.duration_frames + second.duration_frames == 100
        first_brolls = {b.id: b.frame_count for b in first.brolls}
        second_brolls = {b.id: b.frame_count for b in second.brolls}
        # 接缝头 [100,160) 跨在 150 上：两段各拿一半，加起来正好 60 帧
        assert first_brolls["接缝头"] + second_brolls["接缝头"] == 60
        assert first_brolls.get("接缝尾", 0) + second_brolls["接缝尾"] == 40
        first_line = {line["id"]: line for line in first.subtitles["lines"]}["s_跨"]
        second_line = {line["id"]: line for line in second.subtitles["lines"]}["s_跨"]
        assert (first_line["start_frame"], first_line["end_frame"]) == (40, 50)
        assert (second_line["start_frame"], second_line["end_frame"]) == (0, 30)
        assert {b.id: b for b in second.brolls}["接缝头"].transition_in == {}

    def test_整段裁完和原时间轴一致(self):
        """“整段预览”若裁出不一样的时间轴，整片和分段就变成两条代码路。"""
        original = boundary_timeline()

        cut = crop_timeline(original, 0, original.duration_frames)

        assert cut.to_dict() == original.to_dict()


@pytest.mark.parametrize("start, end, match", [
    (200, 200, "片段范围不对"),
    (10, 5, "片段范围不对"),
    (-1, 10, "片段范围不对"),
    (0, 301, "片段范围不对"),
    ("第1帧", 10, "片段起点必须是帧号"),
    (0, "结尾", "片段终点必须是帧号"),
])
def test_非法段范围报中文错误(start, end, match):
    """空段/倒序/越界/非帧号都要当场拒绝，不能悄悄裁出个怪片段。"""
    with pytest.raises(SegmentError, match=match):
        crop_timeline(boundary_timeline(), start, end)


@pytest.mark.parametrize("start, end", [(0, 600), (100, 101), (599, 600), (100, 160)])
def test_施工单帧数就是区间长度(tmp_path, start, end):
    """总时长不变：片段帧数必须等于 end-start，重基把帧数算错就直接多/少帧。"""
    original = fixture_timeline()
    plan = plan_of(crop_timeline(original, start, end), tmp_path)

    assert plan.base.frame_count == end - start
    assert plan.base.start_frame == original.base["in_frame"] + start


def test_相邻两段施工单里的空镜加起来等于原片(tmp_path):
    """结构版“拼接等于整片”：两段空镜帧数之和 == 原片对应区间，且都在段内。"""
    original = boundary_timeline()
    first = plan_of(crop_timeline(original, 100, 150), tmp_path / "前")
    second = plan_of(crop_timeline(original, 150, 200), tmp_path / "后")
    whole = plan_of(original, tmp_path / "整")

    expected = sum(b.frame_count for b in whole.brolls
                   if 100 <= b.start_frame and b.end_frame <= 200)
    got = (sum(b.frame_count for b in first.brolls)
           + sum(b.frame_count for b in second.brolls))
    assert got == expected
    for plan in (first, second):
        for broll in plan.brolls:
            assert 0 <= broll.start_frame < broll.end_frame <= plan.base.frame_count


def test_片段里的音频也正好是段长(tmp_path):
    """音频区间必须和画面同长；BGM 少一帧，拼接处就有一帧静音。"""
    plan = plan_of(crop_timeline(boundary_timeline(), 100, 150), tmp_path)

    assert [(bgm.start_frame, bgm.end_frame) for bgm in plan.bgms] == [(0, 50), (0, 50)]
    assert {bgm.id: bgm.trim_start_frame for bgm in plan.bgms} == {
        "bgm_整段": 100, "bgm_接缝": 0}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    return make_client(tmp_path_factory.mktemp("segment_api"))


@pytest.fixture(scope="module")
def project_id(client):
    timeline = {
        "schema_version": "2.0", "project_id": "x", "fps": "30",
        "duration_frames": 300, "canvas": {"w": 720, "h": 1280},
        "base": {"asset_id": "ast_base", "in_frame": 100, "out_frame": 400},
        "brolls": [], "subtitles": {"enabled": False, "lines": []},
        "audio_tracks": [],
    }
    response = client.post("/api/projects",
                           json={"title": "段边界", "timeline": timeline})
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.parametrize("start, end", [(100, 100), (200, 100)])
def test_空段或倒序段给422(client, project_id, start, end):
    """半开区间下 start==end 是空段；不能静默出 0 帧文件，更不该 200。"""
    response = client.post(f"/api/projects/{project_id}/render/segment",
                           json={"start_frame": start, "end_frame": end})

    assert response.status_code == 422
    assert "片段范围不对" in response.json()["detail"]


def test_负数起点在参数校验层就被拒(client, project_id):
    """帧号不可能为负；这种请求连裁切函数都不该进。"""
    response = client.post(f"/api/projects/{project_id}/render/segment",
                           json={"start_frame": -1, "end_frame": 10})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "start_frame"]
