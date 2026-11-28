"""缩字号（防出框）：出片和预览必须用同一套，比例 ≤1 且幂等。

用户在预览里看到的字号，必须就是出片的字号；以前两边各算各的，
预览刚好、出片缩了（或反过来），用户会以为是两个 bug。
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.subtitle import SubtitleLine, SubtitleStyle, fit_width
from server.domain.render.subtitle_track import subtitle_lines_of
from server.infra.config import AppConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ANIMATIONS = REPO_ROOT / "config" / "text_animations.json"
EFFECTS = REPO_ROOT / "config" / "text_effects.json"
CANVAS = (1080, 1920)
WIDE_TEXT = "可以激活深层肌肉"


def style(size: float = 108.0) -> SubtitleStyle:
    return SubtitleStyle(size=size, x=540, y=1400)


def line(text: str, size: float = 108.0) -> SubtitleLine:
    return SubtitleLine(start_frame=0, end_frame=30, text=text,
                        style=style(size))


def test_最宽比例就是契约里的九成():
    assert fit_width.MAX_WIDTH_RATIO == 0.90


def test_放得下的行比例是一():
    ratio = fit_width.shrink_ratio("短句", style(), CANVAS)

    assert ratio == 1.0


def test_超宽的行比例小于一():
    ratio = fit_width.shrink_ratio(WIDE_TEXT, style(200.0), CANVAS)

    assert 0.0 < ratio < 1.0


def test_缩完刚好等于限宽():
    wide = style(200.0)
    ratio = fit_width.shrink_ratio(WIDE_TEXT, wide, CANVAS)
    shrunk = style(wide.size * ratio)

    assert fit_width.estimated_width(WIDE_TEXT, shrunk, CANVAS) <= (
        CANVAS[0] * fit_width.MAX_WIDTH_RATIO + 1e-6)


def test_缩字是幂等的_预览再算一次不会再缩():
    target, ratio = fit_width.fitted_line(line(WIDE_TEXT, 200.0), style(), CANVAS)
    assert ratio < 1.0

    again, again_ratio = fit_width.fitted_line(target, style(), CANVAS)

    assert again_ratio == 1.0
    assert again.style.size == pytest.approx(target.style.size)


def test_不改字只改字号():
    target, _ = fit_width.fitted_line(line(WIDE_TEXT, 200.0), style(), CANVAS)

    assert target.text == WIDE_TEXT
    assert target.style.size < 200.0


def test_老工程和手调样式不缩():
    assert fit_width.applies({"style_source": {"kind": "measured"}}) is True
    assert fit_width.applies({"style_source": {"kind": "manual"}}) is False
    assert fit_width.applies({}) is False
    assert fit_width.applies(None) is False


def test_出片链路套用缩字并提醒():
    warnings: list = []
    timeline = _Timeline({"enabled": True,
                          "style": {"size_pct": 9.0},
                          "style_source": {"kind": "measured"},
                          "lines": [{"id": "a", "start_frame": 0,
                                     "end_frame": 30, "text": WIDE_TEXT}]})

    lines = subtitle_lines_of(timeline, canvas=CANVAS, warnings=warnings)

    assert lines[0].style.size < 9.0 / 100 * 1920
    assert any(getattr(item, "code", "") == "SUBTITLE_TOO_WIDE" for item in warnings)


class _Timeline:
    """只有字幕/画布/帧率的时间轴替身（`subtitle_lines_of` 只读这些）。"""

    def __init__(self, subtitles: dict) -> None:
        self.subtitles = subtitles
        self.canvas = {"w": CANVAS[0], "h": CANVAS[1]}
        self.fps = 30


def make_client(tmp_path) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       text_animations_file=ANIMATIONS,
                       text_effects_file=EFFECTS,
                       texture_root=tmp_path / "textures")
    return TestClient(create_app(config))


def preview_payload() -> dict:
    return {"subtitles": {"enabled": True,
                          "style": {"font": "特黑体", "size_pct": 9.0},
                          "style_source": {"kind": "measured"},
                          "lines": [{"id": "a", "start_frame": 0,
                                     "end_frame": 30, "text": WIDE_TEXT}]},
            "canvas": {"w": CANVAS[0], "h": CANVAS[1]}, "fps": "30"}


def test_预览也套用同一套缩字(tmp_path):
    client = make_client(tmp_path)

    data = client.post("/api/subtitles/preview.ass", json=preview_payload()).json()

    assert any("太宽" in message for message in data["warnings"])
    # 缩过字号的行会写进行内标签（不缩的行没有 \fs）
    assert "\\fs" in data["ass"]


def test_预览只按一套规则缩一次_不重复缩(tmp_path):
    """`subtitle_lines_of` 已经缩过，预览再套一次必须幂等：只提醒一次、字号不再变小。"""
    client = make_client(tmp_path)
    preview = client.post("/api/subtitles/preview.ass", json=preview_payload()).json()

    warnings: list = []
    timeline = _Timeline(preview_payload()["subtitles"])
    render_line = subtitle_lines_of(timeline, canvas=CANVAS, warnings=warnings)[0]

    assert sum("太宽" in message for message in preview["warnings"]) == 1
    assert sum(getattr(item, "code", "") == "SUBTITLE_TOO_WIDE"
               for item in warnings) == 1
    # 预览 ASS 里的行内字号 = 出片那一行的字号（同一套缩字，不各算一遍）
    assert f"\\fs{_ass_size(render_line.style)}" in preview["ass"]


def _ass_size(style) -> int:
    """和 ASS 写进 `\\fs` 的口径一致（见 fit_width 出来的 style ink 高度）。"""
    from server.domain.subtitle import ass_font_size

    return round(ass_font_size(style.size))

class TestManualLine:
    def test_用户手调过这一行的字号_自动缩字不许改回去(self):
        manual = SubtitleLine(start_frame=0, end_frame=30, text=WIDE_TEXT * 3,
                              style=style(200), manual_style=True)

        got, ratio = fit_width.fitted_line(manual, style(), CANVAS)

        assert ratio == 1.0
        assert got is manual
        assert got.style.size == 200
