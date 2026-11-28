"""转换器测试用的假数据。

抽出来是因为测试拆成了两个文件（转换本身 / 不支持的设置），
夹具得共用 —— 复制一份的话，改一处忘了另一处，两边就说的不是同一件事了。

用假探测而不是真文件：转换规则是纯逻辑，假数据跑得快、看得清、报错也准。
真正"像素对不对"由 tests/test_render_golden.py 和 tests/test_convert_e2e.py 守。
"""

from pathlib import Path

from server.domain.render.assets import MapAssetResolver, MediaDetails
from server.domain.render.plan_from_timeline import plan_from_timeline
from server.domain.timeline import Timeline

BASE = "/fake/ast_base.mp4"
MATERIAL = "/fake/ast_broll.mp4"
BGM = "/fake/ast_bgm.mp4"
AUDIO_ONLY = "/fake/ast_音频当视频用.m4a"

# 假探测结果：源片 720x1280 带声音，空镜素材 1080x1920 没声音，BGM 是纯音频
DETAILS = {
    "ast_base": MediaDetails(width=720, height=1280, frame_count=900,
                             has_audio=True, has_video=True, fps="30"),
    "ast_broll": MediaDetails(width=1080, height=1920, frame_count=120,
                              has_audio=False, has_video=True, fps="30"),
    "ast_bgm": MediaDetails(width=0, height=0, frame_count=0,
                            has_audio=True, has_video=False, fps="30"),
    "ast_音频当视频用": MediaDetails(width=0, height=0, frame_count=0,
                                     has_audio=True, has_video=False, fps="30"),
}


class FakeProbe:
    """按文件名回答案例需要的事实。没准备的素材直接炸，省得测试里造假文件。"""

    def __init__(self, details: dict | None = None) -> None:
        self.details = details or DETAILS

    def details_of(self, path: str) -> MediaDetails:
        stem = str(path).replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if stem not in self.details:
            raise AssertionError(f"测试没准备这个素材的探测结果：{path}")
        return self.details[stem]


def make_resolver(**extra) -> MapAssetResolver:
    paths = {
        "ast_base": BASE,
        "ast_broll": MATERIAL,
        "ast_bgm": BGM,
        "ast_音频当视频用": AUDIO_ONLY,
    }
    paths.update(extra)
    return MapAssetResolver(paths=paths)


def timeline_dict(**overrides) -> dict:
    """一份正常的工程 JSON。用例只覆盖自己关心的那一段。

    单独给字典版本，是因为工程仓库收的是 JSON 字典，不是 Timeline 对象。
    """
    data = {
        "schema_version": "2.0",
        "project_id": "prj_test",
        "fps": "30",
        "duration_frames": 600,
        "canvas": {"w": 720, "h": 1280, "bg": "#101010"},
        "base": {"asset_id": "ast_base", "in_frame": 630, "out_frame": 1230,
                 "audio": {"loudnorm": {"enabled": True, "i": -16.0, "tp": -2.0}}},
        "brolls": [{
            "id": "br_001", "start_frame": 100, "end_frame": 160,
            "asset": {"asset_id": "ast_broll", "src_in_frame": 30},
            "fit": {"mode": "cover_crop"},
        }],
        "subtitles": {
            "enabled": True,
            # 行落在空镜区间 [100,160) 里：普通工程只烧空镜区间内的字幕（P0-D）
            "lines": [{"id": "sub_001", "start_frame": 100, "end_frame": 160,
                       "text": "今天这个价格"}],
        },
        "audio_tracks": [{
            "id": "bgm_001", "kind": "bgm", "asset_id": "ast_bgm",
            "start_frame": 0, "end_frame": 600, "gain_db": -18.0,
            "fade_in_frames": 30, "ducking": {"enabled": True, "ratio": 8.0},
        }],
    }
    data.update(overrides)
    return data


def timeline(**overrides) -> Timeline:
    return Timeline.from_dict(timeline_dict(**overrides))


def convert(project: Timeline, tmp_path, probe=None, custom_resolver=None,
            **options):
    """跑一次转换，返回 PlanResult（施工单 + 路径表 + 提醒）。

    `options` 原样传给 `plan_from_timeline`（比如 style_template /
    animation_catalog），用例不用自己拼参数。
    """
    return plan_from_timeline(project, custom_resolver or make_resolver(),
                              probe or FakeProbe(), Path(tmp_path), **options)
