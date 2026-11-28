"""字体识别：字形网格打分 + 只在明显领先时才改字体。

为什么盯这些：
  1. 字形网格要稳定（同一形状不管多大都打成同一格），不然换个片源就漂
  2. 分数接近时必须回退默认字体 —— 认错字体比不认更糟，用户得自己改
  3. 真拿一段已知字体的字幕视频跑一遍，确认端到端能认出来
"""

import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from server.domain.subtitle import SubtitleLine, SubtitleStyleSpec, build
from server.domain.subtitle.fonts import DEFAULT_FONT, TEHEI_INTERNAL
from server.infra.media import find_ffmpeg
from server.infra.render.fonts import prepare_fonts
from server.infra.subtitle import font_match as fm
from server.infra.subtitle import measure_lines
from server.infra.subtitle.measure_options import MeasureOptions

ROOT = Path(__file__).resolve().parents[1]
ASSETS_FONTS = ROOT / "assets" / "fonts"
CANVAS = (720, 1280)
TEXTS = ["运动没选对", "努力都是白费", "在家跟着练", "四肢的顽固脂肪",
         "坚持下去", "不一样的改变"]


class TestGrid:
    def test_固定大小(self):
        grid = fm._grid(np.ones((40, 120), dtype=bool))

        assert grid.shape == (fm.GRID_ROWS, fm.GRID_COLS)

    def test_同样的形状大小不同也几乎一样(self):
        """字大一点小一点，归一化之后应该是同一张图 —— 不然字号不同就认不出。"""
        small = np.zeros((40, 200), dtype=bool)
        small[8:32, 20:180] = True
        large = np.zeros((80, 400), dtype=bool)
        large[16:64, 40:360] = True

        diff = float(np.abs(fm._grid(small) - fm._grid(large)).mean())

        assert diff < 0.02

    def test_比小区域也不会炸(self):
        grid = fm._grid(np.ones((3, 5), dtype=bool))

        assert grid.shape == (fm.GRID_ROWS, fm.GRID_COLS)
        assert grid.max() <= 1.0


class TestSimilarity:
    def test_同样的密度记满分(self):
        assert fm._density_similarity(0.4, 0.4) == 1.0

    def test_密度差一半明显扣分(self):
        assert fm._density_similarity(0.4, 0.8) < 0.5

    def test_笔画段一样记满分(self):
        facts = {"runs": (40, 50, 60), "height": 100}

        assert fm._run_similarity(facts, facts) == 1.0

    def test_笔画段差得多扣分(self):
        first = {"runs": (10, 12, 14), "height": 100}
        second = {"runs": (40, 50, 60), "height": 100}

        assert fm._run_similarity(first, second) < 0.3


class TestDecide:
    def test_明显领先才采用(self):
        got = fm.decide({"特黑体": 0.60, "思源黑体": 0.85, "OPPO Sans B": 0.70})

        assert got.font == "思源黑体"
        assert got.internal == "Source Han Sans CN Bold"
        assert not got.fallback
        assert got.confidence > 0.5
        assert got.warning == ""

    def test_差距太小回退默认字体(self):
        got = fm.decide({"特黑体": 0.80, "思源黑体": 0.81})

        assert got.font == DEFAULT_FONT
        assert got.internal == TEHEI_INTERNAL
        assert got.fallback
        assert got.confidence <= 0.4
        assert "特黑体" in got.warning

    def test_整体分太低也回退(self):
        got = fm.decide({"特黑体": 0.30, "思源黑体": 0.10})

        assert got.fallback
        assert got.font == DEFAULT_FONT

    def test_没有候选也回退(self):
        got = fm.decide({})

        assert got.fallback
        assert got.font == DEFAULT_FONT
        assert got.scores == {}

    def test_分不清时保留完整的候选分数(self):
        """报告里要能看出各候选差多少，别只给一个结论。"""
        scores = {"特黑体": 0.80, "思源黑体": 0.81}

        assert fm.decide(scores).scores == scores


def _make_video(folder: Path, label: str, encoder) -> Path:
    """造一段已知字体的字幕视频：白字黑边，一行一句。"""
    folder.mkdir(parents=True, exist_ok=True)
    fonts = prepare_fonts(folder, ASSETS_FONTS)
    spec = SubtitleStyleSpec(font=label, size_pct=4.5, color="#FFFFFF",
                             outline_color="#000000", outline_pct=0.4297,
                             position_x=0.5, position_y=0.75)
    lines = [SubtitleLine(start_frame=index * 20, end_frame=(index + 1) * 20,
                          text=text) for index, text in enumerate(TEXTS)]
    build(lines, spec.to_style(CANVAS), CANVAS, Fraction(30, 1)).save(folder / "sub.ass")
    target = folder / "source.mp4"
    subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=0x303030:s=720x1280:r=30:d=%d" % len(TEXTS),
         "-vf", "ass=sub.ass:fontsdir=%s" % fonts, *encoder.args, str(target)],
        check=True, cwd=folder)
    return target


def _samples():
    return [{"start_frame": 2 + index * 20, "end_frame": 18 + index * 20,
             "text": text} for index, text in enumerate(TEXTS)]


@pytest.mark.render
@pytest.mark.parametrize("label", ["特黑体", "思源黑体"])
def test_已知字体的真视频能认出来(label, tmp_path, encoder):
    """端到端：用我们自己的 ASS 管线造片，再让分析链路把字体认回来。"""
    video = _make_video(tmp_path / "clip", label, encoder)

    got = measure_lines(video, _samples(), fonts_dir=ASSETS_FONTS,
                        options={"font_match_rows": len(TEXTS)})

    assert got["font"] == label
    assert got["font_internal"]
    assert got["font_confidence"] > 0.3
    assert got["font_scores"][label] > 0.5
