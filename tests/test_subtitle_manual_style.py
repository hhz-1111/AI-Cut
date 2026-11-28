"""手动调过样式后，逐行量测的 override 不能再盖住用户设置。"""

from server.domain.render.subtitle_track import subtitle_lines_of
from server.domain.timeline.models import Timeline

STYLE = {
    "size_pct": 4.5, "color": "#FFFFFF", "outline_color": "#000000",
    "position_x": 0.5, "position_y": 0.72, "width_scale": 1.0,
    "letter_spacing_pct": 0.0,
}
OVERRIDE = {"size_pct": 6.7, "color": "#FF0000", "width_scale": 1.3}


def _timeline(kind: str) -> Timeline:
    return Timeline.from_dict({
        "project_id": "prj_test", "fps": "30", "duration_frames": 120,
        "canvas": {"w": 720, "h": 1280},
        "base": {"asset_id": "a"},
        "brolls": [],
        "subtitles": {
            "enabled": True,
            "style": STYLE,
            "style_source": {"kind": kind},
            "lines": [{"start_frame": 0, "end_frame": 30, "text": "测试字幕",
                       "style_override": OVERRIDE}],
        },
    })


def test_手动样式时逐行_override_不生效():
    line = subtitle_lines_of(_timeline("manual"))[0]
    assert line.style is None


def test_量测样式时逐行_override_生效():
    line = subtitle_lines_of(_timeline("measured"), canvas=(720, 1280))[0]
    assert line.style is not None
    assert line.style.primary_color == "#FF0000"
