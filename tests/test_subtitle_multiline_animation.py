"""多行字幕 + 入场动画 / 逐行样式 / 多行底框（审计 P0-1、P1-2、P2-6）。

盯三件事：
  1. 两行字带动画时**各自排版**（每行自己的 y），换行符不生成 `\\N` 事件，
     不会被拼成一条横线、也不会超出画布；
  2. 带动画的行也带全套逐行样式标签（字体/粗体/描边/阴影）；
  3. 多行 + 底框：每个视觉行各画一个框（以前整块不画）。
"""

import re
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
from server.domain.render.subtitle_track import _override_style

FPS = Fraction(30, 1)
CANVAS = (720, 1280)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"
BASE = SubtitleStyle(font="思源黑体", x=360, y=900)
TWO_ROWS = "第一行字幕\n第二行字幕"


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CONFIG)


def dialogues(catalog, line, style=None) -> list[str]:
    content = build([line], style or BASE, CANVAS, FPS, catalog).content
    return [row for row in content.splitlines() if row.startswith("Dialogue:")]


def text_events(rows: list[str]) -> list[str]:
    return [row for row in rows if row.startswith("Dialogue: 1,")]


def pos_ys(rows: list[str]) -> list[int]:
    """事件里静态 `\\pos(x,y)` 的 y（多行行中心靠它判断）。"""
    values = set()
    for row in rows:
        for match in re.finditer(r"\\pos\((-?\d+),(-?\d+)\)", row):
            values.add(int(match.group(2)))
    return sorted(values)


class TestMultilineAnimation:
    def test_多行带动画_每行各自排版(self, catalog):
        animated = dialogues(catalog, SubtitleLine(
            0, 90, TWO_ROWS, animation=AnimationSpec(preset="wave_in", frames=15)))
        static = dialogues(catalog, SubtitleLine(0, 90, TWO_ROWS))

        assert len(pos_ys(text_events(animated))) == 2
        # 和静态多行的行中心完全一致（复用 multiline_events 的行距/pos 公式）
        assert pos_ys(text_events(animated)) == pos_ys(text_events(static))

    def test_换行符不单独成为事件(self, catalog):
        rows = text_events(dialogues(catalog, SubtitleLine(
            0, 90, TWO_ROWS, animation=AnimationSpec(preset="fade_in", frames=15))))
        bodies = [row.split(",,")[-1] for row in rows]

        assert all(body.strip() != r"\N" for body in bodies)
        assert "\\N" not in "".join(bodies)

    def test_每行字都在自己的行里(self, catalog):
        rows = text_events(dialogues(catalog, SubtitleLine(
            0, 90, TWO_ROWS, animation=AnimationSpec(preset="wave_in", frames=15))))
        ys = pos_ys(rows)

        # 两行的字分别落在两个 y 上，且都在画布内
        assert len(ys) == 2 and ys[0] < ys[1]
        assert all(0 < y < CANVAS[1] for y in ys)
        assert all(0 <= int(x) <= CANVAS[0]
                   for row in rows
                   for x in re.findall(r"\\pos\((\d+),", row))

    def test_跨行逐字高亮下标算上换行符(self, catalog):
        # "第一行字幕" 5 字 + 换行符 = 第二行第一个字的下标 6
        line = SubtitleLine(0, 90, TWO_ROWS,
                            highlight=({"start": 6, "end": 7, "color": "#FF0000"},),
                            animation=AnimationSpec(preset="fade_in", frames=15))

        rows = text_events(dialogues(catalog, line))
        red = [row for row in rows if "\\c&H000000FF" in row]

        assert red, "第二行的第一个字应该被染红"
        # 红标签插在"第"和"二"之间，所以用剩下的字判断是哪一行
        assert all("二行字幕" in row for row in red)
        assert all("\\c&H000000FF" not in row
                   for row in rows if "一行字幕" in row)

    def test_带动画的逐行样式标签齐全(self, catalog):
        style = _override_style(BASE, {"font": "OPPO Sans H", "bold": False,
                                       "outline_pct": 1.0, "shadow_pct": 0.5},
                                CANVAS)
        rows = text_events(dialogues(catalog, SubtitleLine(
            0, 90, TWO_ROWS, style=style,
            animation=AnimationSpec(preset="fade_in", frames=15))))

        first = rows[0]
        assert "\\fnOPPOSans H" in first
        assert "\\b0" in first
        assert "\\bord" in first
        assert "\\shad" in first


class TestMultilineBox:
    def test_多行底框每行一个(self, catalog):
        style = SubtitleStyle(font="思源黑体", x=360, y=900, opaque_box=True,
                              box_color="#101010", box_alpha=200, box_radius=0)
        rows = dialogues(catalog, SubtitleLine(0, 60, TWO_ROWS), style)

        boxes = [row for row in rows if row.startswith("Dialogue: 0,")]
        assert len(boxes) == 2
        assert len(pos_ys(boxes)) == 2

    def test_单行底框还是一个(self, catalog):
        style = SubtitleStyle(font="思源黑体", x=360, y=900, opaque_box=True)
        rows = dialogues(catalog, SubtitleLine(0, 60, "只有一行"), style)

        assert len([row for row in rows if row.startswith("Dialogue: 0,")]) == 1

    def test_行内底框覆盖也能画出来(self, catalog):
        style = _override_style(BASE, {"box_enabled": True, "box_color": "#101010",
                                       "box_alpha": 200, "box_radius_pct": 30},
                                CANVAS)
        rows = dialogues(catalog, SubtitleLine(0, 60, "只有一行", style=style))

        box = [row for row in rows if row.startswith("Dialogue: 0,")][0]
        assert r"\1c&H101010&" in box and r"\1a&HC8&" in box
        assert " b " in box                 # 30% 圆角 → 四段贝塞尔


# ---------- 真渲染：两行在动画里仍然是两行，且不出画布 ----------

RENDER_CANVAS = (720, 1280)
RENDER_FRAMES = 40


@pytest.mark.render
def test_多行动画真渲染_两行分开且不出画布(tmp_path, encoder):
    from golden import clip_factory as clips
    from golden.pixel import read_frame
    from server.infra.render import (AssSpec, BaseSpec, Canvas, RenderPlan,
                                     build_graph, render)

    def _render(encoder, animation, name: str):
        style = SubtitleStyle(font="Arial", size=84, primary_color="#FFFFFF",
                              outline_width=0, shadow_depth=0, bold=True, y=1347)
        line = SubtitleLine(0, RENDER_FRAMES, TWO_ROWS, animation=animation)
        ass = tmp_path / f"{name}.ass"
        build([line], style, RENDER_CANVAS, FPS,
              catalog=load_catalog(CONFIG)).save(ass)
        plan = RenderPlan(
            canvas=Canvas(width=RENDER_CANVAS[0], height=RENDER_CANVAS[1]),
            fps=FPS,
            base=BaseSpec(source_index=0, width=RENDER_CANVAS[0],
                          height=RENDER_CANVAS[1], frame_count=RENDER_FRAMES,
                          has_audio=False),
            subtitles=AssSpec.of(ass),
        )
        graph = build_graph(plan, str(base), {"base": str(base)})
        return render(graph, tmp_path / f"{name}.mp4", total_frames=RENDER_FRAMES,
                      fps=float(FPS), encoder=encoder.name).output

    def _ink_rows(output: Path, frame: int) -> list[int]:
        raw = read_frame(output, frame, RENDER_CANVAS)
        rows = []
        for y in range(RENDER_CANVAS[1]):
            line = raw[y * RENDER_CANVAS[0] * 3:(y + 1) * RENDER_CANVAS[0] * 3]
            if any(min(line[i], line[i + 1], line[i + 2]) > 140
                   for i in range(0, len(line), 3)):
                rows.append(y)
        return rows

    def _groups(rows: list[int]) -> list[tuple[int, int]]:
        groups: list[tuple[int, int]] = []
        for value in rows:
            if groups and value - groups[-1][1] <= 3:
                groups[-1] = (groups[-1][0], value)
            else:
                groups.append((value, value))
        return groups

    base = clips.make_solid(tmp_path / "base.mp4", "000000", RENDER_FRAMES,
                            encoder, size=RENDER_CANVAS)
    static = _render(encoder, None, "static")
    animated = _render(encoder, AnimationSpec(preset="wave_in", frames=15), "anim")

    static_groups = _groups(_ink_rows(static, RENDER_FRAMES - 1))
    animated_groups = _groups(_ink_rows(animated, RENDER_FRAMES - 1))

    assert len(static_groups) == 2, f"静态两行应该是两段墨迹，实际 {static_groups}"
    assert len(animated_groups) == 2, f"带动画的两行被拼成一行：{animated_groups}"
    for static_group, animated_group in zip(static_groups, animated_groups):
        assert abs(static_group[0] - animated_group[0]) <= 4
        assert abs(static_group[1] - animated_group[1]) <= 4
