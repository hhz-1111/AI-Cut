"""多行、行距、逐字颜色/描边的 ASS 生成。"""

from fractions import Fraction

from server.domain.subtitle import SubtitleLine, SubtitleStyle, build

FPS = Fraction(30, 1)
CANVAS = (720, 1280)


def _dialogues(text, **kwargs):
    style = SubtitleStyle(font="思源黑体", x=360, y=900)
    line = SubtitleLine(0, 30, text, **kwargs)
    doc = build([line], style, CANVAS, FPS)
    return [row for row in doc.content.splitlines() if row.startswith("Dialogue:")]


def test_换行会拆成多条事件并保留行距():
    rows = _dialogues("上\n下", style=None)
    assert len(rows) == 2
    assert r"\pos(" in rows[0] and r"\pos(" in rows[1]
    assert rows[0].split(r"\pos(")[1] != rows[1].split(r"\pos(")[1]


def test_逐字颜色和描边写进行内标签():
    rows = _dialogues("上下", highlight=(
        {"start": 1, "end": 2, "color": "#FF0000", "outline_color": "#00FF00"},))
    assert r"\c&H000000FF" in rows[0]      # 红，BGR
    assert r"\3c&H0000FF00" in rows[0]     # 绿，BGR


def test_没有覆盖时仍写基础颜色():
    rows = _dialogues("上下")
    assert r"\c&H00FFFFFF" in rows[0]
    assert r"\3c&H00000000" in rows[0]
