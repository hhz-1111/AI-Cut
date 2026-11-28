"""带动画的行怎么写进 ASS（ass_writer + ass_animated 的接缝）。

盯四件事：
  1. 不给预设表 = 老行为，一个字都不变
  2. 带动画的行展开成多条事件，且都落在这一行的播放窗口里
  3. 逐字预设按字拆开，每个字各自错开
  4. 底框还在（而且比文字低一层）
"""

from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.subtitle import (
    AnimationSpec,
    SubtitleLine,
    SubtitleStyle,
    build,
    load_catalog,
)

FPS = Fraction(30, 1)
CANVAS = (1080, 1920)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CONFIG)


def rows(content: str, layer: int = 1) -> list[str]:
    prefix = f"Dialogue: {layer},"
    return [row for row in content.splitlines() if row.startswith(prefix)]


def make(line: SubtitleLine, catalog=None, style: SubtitleStyle | None = None) -> str:
    return build([line], style or SubtitleStyle(), CANVAS, FPS, catalog).content


def plain_line(**kwargs) -> SubtitleLine:
    data = {"start_frame": 30, "end_frame": 120, "text": "测试字幕"}
    data.update(kwargs)
    return SubtitleLine(**data)


class TestNoCatalog:
    def test_不给预设表就是老行为(self):
        content = make(plain_line())

        assert len(rows(content)) == 1
        assert "\\alpha" not in content
        assert "\\move" not in content

    def test_有动画字段但没给预设表也按静态走(self):
        line = plain_line(animation=AnimationSpec(preset="fade_in", frames=15))

        content = make(line)

        assert len(rows(content)) == 1
        assert "\\alpha" not in content

    def test_没动画的行不受影响(self, catalog):
        animated = make(plain_line(animation=AnimationSpec(preset="fade_in", frames=15)),
                        catalog)
        static = make(plain_line(), catalog)

        assert rows(static) == rows(make(plain_line()))


class TestWholeLine:
    def test_渐显展开成动画加保持两条(self, catalog):
        line = plain_line(animation=AnimationSpec(preset="fade_in", frames=15))

        content = make(line, catalog)

        lines = rows(content)
        assert len(lines) == 2
        assert "\\alpha&HFF&" in lines[0]
        assert "\\t(0,500,\\alpha&H00&)" in lines[0]
        assert "\\alpha" not in lines[1]

    def test_时间都落在这一行里(self, catalog):
        line = plain_line(start_frame=30, end_frame=120,
                          animation=AnimationSpec(preset="pop_in", frames=15))

        for row in rows(make(line, catalog)):
            start, end = _times(row)
            assert start >= 30 and end <= 120

    def test_上滑动用move而且没有pos(self, catalog):
        line = plain_line(animation=AnimationSpec(preset="slide_up", frames=15))

        first = rows(make(line, catalog))[0]

        assert "\\move(" in first
        assert "\\pos(" not in first


class TestPerChar:
    def test_逐字按字拆事件(self, catalog):
        line = plain_line(start_frame=30, end_frame=150, text="测试",
                          animation=AnimationSpec(preset="wave_in", frames=60))

        content = make(line, catalog)
        lines = rows(content)
        chars = [row[-1] for row in lines]

        # 每个字多段 \move（路径按帧采样后拆折线）+ 一条保持；同一个字的事件连在一起
        assert len(lines) >= 6
        assert chars == sorted(chars, key=lambda char: 0 if char == "测" else 1)
        assert "\\move(" in lines[0]
        assert "\\move(" not in lines[-1]        # 最后一条是保持

    def test_每个字的起点一个比一个晚(self, catalog):
        line = plain_line(start_frame=30, end_frame=210, text="测试字幕",
                          animation=AnimationSpec(preset="leap_in", frames=36))

        starts = [(_times(row)[0], row[-1]) for row in rows(make(line, catalog))
                  if "\\move(" in row]

        first = next(item for item in starts if item[1] == "测")
        last = next(item for item in starts if item[1] == "幕")
        assert last[0] > first[0]


class TestBoxAndErrors:
    def test_底框还在而且比字低一层(self, catalog):
        line = plain_line(animation=AnimationSpec(preset="fade_in", frames=15))
        style = SubtitleStyle(opaque_box=True)

        content = make(line, catalog, style)

        assert len(rows(content, layer=0)) == 1
        assert len(rows(content, layer=1)) == 2
        box = rows(content, layer=0)[0]
        assert "\\p1" in box

    def test_动画行起止反了也要报错(self, catalog):
        from server.domain.subtitle import AssError

        line = plain_line(start_frame=100, end_frame=50,
                          animation=AnimationSpec(preset="fade_in", frames=15))

        with pytest.raises(AssError):
            make(line, catalog)


def _times(row: str) -> tuple[int, int]:
    """把 Dialogue 行里的起止时间转回帧号（只给测试用，够粗就行）。"""
    parts = row.split(",")
    return (_frames(parts[1]), _frames(parts[2]))


def _frames(text: str) -> int:
    hours, minutes, rest = text.split(":")
    seconds, centis = rest.split(".")
    total = int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(centis) / 100
    return round(total * float(FPS))
