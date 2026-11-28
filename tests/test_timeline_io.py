"""时间轴的存取测试。

重点是一件容易忽略的事：**存下去再读回来，必须一模一样**。
不一致的话，前端改一个字段、保存、再打开，数据就悄悄变了 —— 这种 bug 极难查。
"""

from fractions import Fraction

import pytest

from server.domain.timeline import AudioTrack, Broll, Timeline


def sample_dict() -> dict:
    """照 TECH_DESIGN §3.1 的工程 JSON 结构写一份，字段尽量都用上。"""
    return {
        "schema_version": "2.0",
        "project_id": "prj_test",
        "fps": "30000/1001",
        "duration_frames": 5400,
        "canvas": {"w": 1080, "h": 1920, "sar": "1:1", "bg": "#000000"},
        "base": _sample_base(),
        "brolls": [_sample_broll()],
        "subtitles": {
            "enabled": True,
            "lines": [{"id": "sub_001", "start_frame": 375, "end_frame": 400, "text": "你好"}],
        },
        "audio_tracks": [_sample_track()],
        "image_overlays": [{"id": "img_ov_001", "asset_id": "ast_img_logo"}],
        "output": {"w": 1080, "h": 1920, "vcodec": "h264_nvenc"},
        "meta": {"type": "edit_existing", "tags": ["女装"]},
    }


def _sample_base() -> dict:
    return {
        "asset_id": "ast_base_001",
        "in_frame": 630,
        "out_frame": 5400,
        "audio": {"loudnorm": {"enabled": True, "i": -14.0, "tp": -1.5}},
    }


def _sample_broll() -> dict:
    return {
        "id": "br_001",
        "start_frame": 375,
        "end_frame": 540,
        "status": "confirmed",
        "confidence": 0.92,
        "semantics": {"category": "利益点"},
        "asset": {"asset_id": "ast_broll_778", "src_in_frame": 45, "speed": 1.0},
        "fit": {"mode": "cover_crop", "bg": "#000000"},
        "transition_in": {"type": "fade", "frames": 8},
        "overlays": [{"id": "ov_001", "type": "image"}],
        "locked": True,
    }


def _sample_track() -> dict:
    return {
        "id": "bgm_001",
        "kind": "bgm",
        "asset_id": "ast_audio_033",
        "start_frame": 0,
        "end_frame": 5400,
        "gain_db": -18.0,
        "fade_in_frames": 45,
        "ducking": {"enabled": True, "threshold": 0.05},
    }


def test_读一份完整工程():
    timeline = Timeline.from_dict(sample_dict())

    assert timeline.project_id == "prj_test"
    assert timeline.duration_frames == 5400
    assert timeline.schema_version == "2.0"


def test_帧率必须是分数():
    """29.97 用 float 会漂，读进来就得是 Fraction。"""
    timeline = Timeline.from_dict(sample_dict())

    assert timeline.fps == Fraction(30000, 1001)
    assert timeline.fps != Fraction(2997, 100)


def test_帧率也能读整数写法():
    data = sample_dict()
    data["fps"] = 30

    assert Timeline.from_dict(data).fps == Fraction(30, 1)


def test_空镜读成对象不是字典():
    timeline = Timeline.from_dict(sample_dict())
    broll = timeline.brolls[0]

    assert isinstance(broll, Broll)
    assert broll.id == "br_001"
    assert broll.asset["asset_id"] == "ast_broll_778"
    assert broll.locked is True


def test_音轨读成对象():
    track = Timeline.from_dict(sample_dict()).audio_tracks[0]

    assert isinstance(track, AudioTrack)
    assert track.kind == "bgm"
    assert track.wants_ducking() is True


def test_存取一圈后稳定不再变():
    """这条才是真正该守的契约。

    to_dict 会把缺省值补全（loop、segments、transition_out 这些），
    所以"第一次读出来的 JSON 和原始 JSON 逐字相同"是不现实的要求 ——
    前端少传几个可选字段，存回去就会多出默认值，这没错。

    真正要保证的是**再也不变**：第二次往返和第一次结果完全一致。
    不然每存一次盘，工程文件就悄悄长一点。
    """
    first = Timeline.from_dict(sample_dict()).to_dict()
    second = Timeline.from_dict(first).to_dict()

    assert second == first


def test_原始数据一个都不丢():
    """补全默认值可以，但传进来的东西不能丢。"""
    original = sample_dict()
    back = Timeline.from_dict(original).to_dict()

    for key in ("canvas", "base", "subtitles", "image_overlays", "output", "meta"):
        assert back[key] == original[key], f"{key} 这一块读丢了"
    assert back["brolls"][0]["asset"] == original["brolls"][0]["asset"]
    assert back["brolls"][0]["semantics"] == original["brolls"][0]["semantics"]
    assert back["audio_tracks"][0]["ducking"] == original["audio_tracks"][0]["ducking"]


def test_缺字段时有合理默认():
    """前端可能只传必填的三个字段，剩下的该有默认值而不是炸掉。"""
    timeline = Timeline.from_dict({
        "project_id": "prj_min",
        "fps": "30",
        "duration_frames": 300,
    })

    assert timeline.mode == "rework"
    assert timeline.brolls == []
    assert timeline.audio_tracks == []
    assert timeline.canvas == {}
    assert timeline.schema_version == "2.0"


def test_必填字段缺了要报错():
    with pytest.raises(KeyError):
        Timeline.from_dict({"fps": "30", "duration_frames": 300})


def test_读进来的字段能被改():
    """from_dict 不能把 JSON 里的嵌套结构原样挂在对象上 —— 那样改一下会连带改到原始数据。"""
    data = sample_dict()
    timeline = Timeline.from_dict(data)

    timeline.brolls[0].asset["asset_id"] = "改了"
    timeline.canvas["w"] = 720

    assert data["brolls"][0]["asset"]["asset_id"] == "ast_broll_778"
    assert data["canvas"]["w"] == 1080
