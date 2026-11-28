"""导出前预检：字幕会不会压到角标/警示语。

角标位置固定不让动，所以只能拦住"字幕跑下去压住它"这种情况，
并且要指出是哪一条、哪一秒 —— 只说"有重叠"用户没法改。
"""

from server.domain.render.overlay_check import OverlayBox, check_overlays
from server.domain.timeline import Timeline

CANVAS = (360, 640)
TENCENT = OverlayBox(key="warning_tencent", label="腾讯警示语",
                     x0=0.4009, y0=0.8610, x1=0.9491, y1=0.9443)


def _timeline(style=None, start=10, end=20) -> Timeline:
    subtitles = {"enabled": True,
                 "lines": [{"id": "se_1", "start_frame": start, "end_frame": end,
                            "text": "今天教你一个动作"}]}
    if style is not None:
        subtitles["style"] = style
    return Timeline.from_dict({
        "project_id": "prj_000000000000", "fps": "30", "duration_frames": 42,
        "canvas": {"w": CANVAS[0], "h": CANVAS[1]},
        "base": {"asset_id": "ast_base_001"},
        "brolls": [{"id": "br_1", "start_frame": 10, "end_frame": 20,
                    "asset": {"asset_id": "ast_mat"}}],
        "subtitles": subtitles,
        "audio_tracks": [],
    })


class TestOverlayCheck:
    def test_默认字幕位置不压警示语(self):
        problems, warnings = check_overlays(_timeline(), CANVAS, [TENCENT])

        assert problems == []
        assert warnings == []

    def test_字幕拖太低会压警示语并说清楚(self):
        timeline = _timeline(style={"position_y": 0.92})

        problems, _ = check_overlays(timeline, CANVAS, [TENCENT])

        assert len(problems) == 1
        assert "第 1 条字幕" in problems[0]
        assert "腾讯警示语" in problems[0]
        assert "00:00.33" in problems[0]

    def test_不在这段空镜里的字幕不参与预检(self):
        # 第 10~20 帧才有空镜，角标只在那里出现；30~40 帧的字幕不归这次管
        timeline = _timeline(style={"position_y": 0.92}, start=30, end=40)

        problems, _ = check_overlays(timeline, CANVAS, [TENCENT])

        assert problems == []

    def test_没开角标就不用预检(self):
        problems, warnings = check_overlays(_timeline(style={"position_y": 0.95}),
                                            CANVAS, [])

        assert problems == []
        assert warnings == []

    def test_画布不是9比16给提醒但不拦(self):
        timeline = _timeline()

        problems, warnings = check_overlays(timeline, (640, 360), [TENCENT])

        assert problems == []
        assert any("9:16" in item for item in warnings)
