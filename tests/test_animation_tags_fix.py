"""审计报告（`workspace/reports/anim_effect/anim_presets_audit.md`）修复的锁定。

不跑 ffmpeg，全部是"生成出来的事件/标签 → 反推画面值 → 和配置曲线比"的数值测试。
盯六件事（对应审计 §2.1~§2.6）：
  1. 移动轨道（slide_up / wave_in / leap_in）按帧采样、ease 不再被丢成匀速，误差 ≤2px；
  2. 向上擦除的 clip 盒贴住字框，前后不再各空转 20% 时长；
  3. 字距进逐字中心和擦除宽度（换样式后逐字/整句排版不再窄一截）；
  4. 带缓动的缩放轨道逐帧采样，缩小 II 中段误差从 0.155 压到 ≤0.03；
  5. 逐字窗口按本行剩余帧数夹住，事件结束夹到行尾（不再越界 1 帧）；
  6. `spring_in` 末帧 scale 从 1.0005 改回 1.0。
"""

import re
from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.subtitle.animation_cells import (
    cell_windows, char_centers, make_layout,
)
from server.domain.subtitle.animation_curve import sample_track
from server.domain.subtitle.animation_preset_io import load_catalog
from server.domain.subtitle.animation_presets import AnimationPreset, TrackKey
from server.domain.subtitle.animation_tag_draw import (
    CLIP_HEIGHT_RATIO, CLIP_PAD_RATIO,
)
from server.domain.subtitle.animation_tags import build_events
from server.domain.subtitle.text_width import char_ratio

FPS = Fraction(30, 1)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"
INK = 84.0
CENTER = (540.0, 1400.0)
#: 审计实测：墨迹高 56 时真字框 62px（裁切/擦除都按这个比例判断空转）。
TEXT_BOX_RATIO = 62 / 56


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CONFIG)


def layout_of(text: str = "默认文本", start: int = 100, end: int = 190,
              spacing: float = 0.0):
    return make_layout(text, start, end, CENTER, INK, letter_spacing_px=spacing)


def events_of(catalog, preset_id: str, text: str = "默认文本",
              frames: int = 15, start: int = 100, end: int = 190,
              spacing: float = 0.0):
    return build_events(layout_of(text, start, end, spacing),
                        catalog.get(preset_id), frames, FPS)


def _move_y_at(moves, frame: int) -> float:
    """按 \\move 折线反推某一帧的 y（和 libass 的线性插值同口径）。"""
    if frame <= moves[0].start_frame:
        return moves[0].move[1]
    if frame >= moves[-1].end_frame:
        return moves[-1].move[3]
    for event in moves:
        if event.start_frame <= frame <= event.end_frame:
            x1, y1, x2, y2 = event.move[:4]
            span = event.end_frame - event.start_frame
            ratio = 0.0 if span <= 0 else (frame - event.start_frame) / span
            return y1 + (y2 - y1) * ratio
    return moves[-1].move[3]


def _scale_breaks(tags: str) -> list[tuple[float, int]]:
    """从标签串里取出 (毫秒, fscy 百分比) 断点，第一段是事件起手的 `\\fscy`。"""
    head = re.search(r"\\fscy(-?\d+)", tags)
    breaks = [(0.0, int(head.group(1)))] if head else []
    for chunk in tags.split("\\t(")[1:]:
        body = chunk.split(")")[0]
        _, to_ms, value = body.split(",", 2)
        found = re.search(r"\\fscy(-?\d+)", value)
        if found is None:
            continue
        breaks.append((float(to_ms), int(found.group(1))))
    return breaks


def _scale_at(breaks, frame: int) -> float:
    """某一帧画出来的 scale 倍数（断点之间线性插值，和 libass 一致）。"""
    if not breaks:
        return 1.0
    time_ms = frame * 1000 / float(FPS)
    if time_ms <= breaks[0][0]:
        return breaks[0][1] / 100.0
    for (ms_a, va), (ms_b, vb) in zip(breaks, breaks[1:]):
        if ms_a <= time_ms <= ms_b:
            ratio = 0.0 if ms_b == ms_a else (time_ms - ms_a) / (ms_b - ms_a)
            return (va + (vb - va) * ratio) / 100.0
    return breaks[-1][1] / 100.0


def _clip_boxes(tags: str) -> list[tuple[int, int, int, int]]:
    boxes = []
    for chunk in tags.split("\\clip(")[1:]:
        boxes.append(tuple(int(item) for item in chunk.split(")")[0].split(",")))
    return boxes


class TestMoveEase:
    """§2.1：`\\move` 只连线关键帧时刻 → ease 被丢成匀速（中段差 19px）。"""

    def test_上滑按帧采样后逐帧误差不超过2像素(self, catalog):
        preset = catalog.get("slide_up")
        events = events_of(catalog, "slide_up")
        moves = [event for event in events if event.move]

        assert len(moves) >= 2, "单段直线就是匀速，ease 又被丢了"
        worst = max(
            abs(_move_y_at(moves, frame)
                - (CENTER[1] + sample_track(preset.tracks["move_y"],
                                           (frame - 100) / 15) * INK))
            for frame in range(100, 116))
        assert worst <= 2.0, f"逐帧最大误差 {worst:.2f}px"

    def test_上滑首尾位置和总时长不变(self, catalog):
        moves = [event for event in events_of(catalog, "slide_up") if event.move]

        assert moves[0].move[1] == pytest.approx(CENTER[1] + 0.9 * INK)
        assert moves[-1].move[3] == pytest.approx(CENTER[1])
        assert sum(move.move[5] for move in moves) == pytest.approx(500, abs=3)

    def test_构造带ease的移动轨道_折线贴住曲线(self):
        """直接构造一条强 ease-out 的 move_y：折线中间点必须在曲线上（≤2px）。"""
        preset = AnimationPreset(
            id="ease_move", name="测试用",
            tracks={"move_y": (TrackKey(0.0, 0.6, (0.33, 1.0, 0.68, 1.0)),
                               TrackKey(1.0, -0.2))},
        )
        events = build_events(layout_of(), preset, 15, FPS)
        moves = [event for event in events if event.move]

        worst = max(
            abs(_move_y_at(moves, frame)
                - (CENTER[1] + sample_track(preset.tracks["move_y"],
                                           (frame - 100) / 15) * INK))
            for frame in range(100, 116))
        assert worst <= 2.0


class TestClipBox:
    """§2.2：擦除盒比字框高太多 → 前 20% 没内容、后 20% 已满（40% 时长空转）。"""

    def test_盒子前后空转不超过一成时长(self):
        box_h = CLIP_HEIGHT_RATIO * INK + 2 * CLIP_PAD_RATIO * INK
        slack = (box_h - TEXT_BOX_RATIO * INK) / 2 / box_h

        assert slack <= 0.10, f"开始还有 {slack:.0%} 时长在擦空白"
        assert 1 - slack >= 0.90, f"到 {1 - slack:.0%} 就擦满了，后面空转"
        assert box_h <= 1.25 * INK, "盒子又变高了（原来 1.7 倍）"

    def test_擦除最后一帧盖住整个字框(self, catalog):
        boxes = _clip_boxes(events_of(catalog, "wipe_up")[0].tags)
        first, last = boxes[0], boxes[-1]

        assert first[3] - first[1] < 2                 # 起手确实还没露
        assert last[1] < CENTER[1] - TEXT_BOX_RATIO * INK / 2
        assert last[3] > CENTER[1] + TEXT_BOX_RATIO * INK / 2


class TestLetterSpacing:
    """§2.3：字距没进动画几何 → 逐字行窄 13%、擦除左右被裁。"""

    def test_逐字中心把字距算进去(self):
        plain = char_centers("默认文本", 540.0, INK)
        spaced = char_centers("默认文本", 540.0, INK, letter_spacing_px=10.0)

        assert (spaced[-1] - spaced[0]) - (plain[-1] - plain[0]) == pytest.approx(30)
        assert (spaced[0] + spaced[-1]) / 2 == pytest.approx(540.0)

    def test_整行宽度等于逐字中心展开的宽度(self):
        layout = layout_of(spacing=10.0)
        widths = [char_ratio(char) * INK for char in layout.text]
        span = (layout.char_centers[-1] - layout.char_centers[0]
                + (widths[0] + widths[-1]) / 2)

        assert span == pytest.approx(layout.text_width, abs=2)
        assert layout.text_width - layout_of(spacing=0.0).text_width == pytest.approx(30)

    def test_擦除框宽度跟着字距变(self, catalog):
        plain = _clip_boxes(events_of(catalog, "wipe_up", spacing=0.0)[0].tags)
        spaced = _clip_boxes(events_of(catalog, "wipe_up", spacing=10.0)[0].tags)

        grow = (spaced[0][2] - spaced[0][0]) - (plain[0][2] - plain[0][0])
        assert grow == pytest.approx(30, abs=2)

    def test_画布换算和_fsp同口径(self):
        from server.domain.subtitle.ass_animated import _letter_spacing_px
        from server.domain.subtitle.style import SubtitleStyle

        style = SubtitleStyle(letter_spacing=12.0)
        assert _letter_spacing_px(style, (1080, 1920)) == pytest.approx(12.0)
        assert _letter_spacing_px(style, (720, 1280)) == pytest.approx(8.0)

    def test_打字机逐字位置也带上样式字距(self, catalog):
        """从样式进 ASS 的整条路上，逐字 `\\pos` 必须和 char_centers 一致。"""
        from server.domain.subtitle import (AnimationSpec, SubtitleLine,
                                            SubtitleStyle, build)

        style = SubtitleStyle(letter_spacing=12.0)
        line = SubtitleLine(start_frame=0, end_frame=90, text="默认文本",
                            animation=AnimationSpec(preset="typewriter_1", frames=15))
        content = build([line], style, (1080, 1920), FPS, catalog).content
        positions = [int(item) for item in re.findall(r"\\pos\((-?\d+),", content)]

        ink = style.ink_height_at((1080, 1920))
        _, _, _, _, center_x, _ = style.scaled_values((1080, 1920))
        expected = char_centers("默认文本", float(center_x), ink,
                                width_scale=style.width_scale,
                                letter_spacing_px=12.0)
        assert positions == [round(item) for item in expected]


class TestEaseAccuracy:
    """§2.4：`\\t` 折线太粗（缩小 II 中段差 0.155 ≈ 10%）。"""

    @pytest.mark.parametrize("preset_id", ["shrink_in_2", "pop_in", "shrink_in",
                                           "enlarge_in"])
    def test_缩放曲线逐帧误差不超过0点03(self, catalog, preset_id):
        preset = catalog.get(preset_id)
        breaks = _scale_breaks(events_of(catalog, preset_id)[0].tags)

        worst = max(abs(_scale_at(breaks, frame)
                        - sample_track(preset.tracks["scale"], frame / 15))
                    for frame in range(16))
        assert worst <= 0.03, f"{preset_id} 误差 {worst:.3f}"

    def test_缩小II中段不再差一成(self, catalog):
        """审计 §2.4 的原始反例：15 帧动画的第 12 帧应为 1.523。"""
        preset = catalog.get("shrink_in_2")
        breaks = _scale_breaks(events_of(catalog, "shrink_in_2")[0].tags)

        drawn = _scale_at(breaks, 12)
        assert drawn == pytest.approx(sample_track(preset.tracks["scale"], 12 / 15),
                                      abs=0.03)
        assert drawn == pytest.approx(1.523, abs=0.03)

    def test_弹簧过冲和回弹都保留(self, catalog):
        tags = events_of(catalog, "spring_in", frames=30)[0].tags
        scales = [int(value) / 100 for _, value in _scale_breaks(tags)]

        assert max(scales) > 1.3        # 过冲到 1.35 左右
        assert min(scales) < 0.9        # 再压到 0.88 左右


class TestCellWindowClamp:
    """§2.5：逐字窗口 round 溢出 → 比设定多 1 帧、拖满整行会画到下一行。"""

    def test_窗口不超过本行剩余帧(self, catalog):
        for line_frames in (1, 2, 3, 5, 8, 15, 39, 90):
            windows = cell_windows("测试字幕", 0, line_frames,
                                   catalog.get("wave_in"),
                                   line_frames=line_frames)
            for _char, start, anim in windows:
                assert start + anim <= line_frames

    def test_所有事件都落在本行里(self, catalog):
        wave = catalog.get("wave_in")
        for line_frames in (1, 2, 3, 5, 8, 15, 30, 39, 60, 90):
            layout = layout_of("测试字幕", 100, 100 + line_frames)
            for frames in (1, max(1, line_frames // 2), line_frames):
                for event in build_events(layout, wave, frames, FPS):
                    assert 100 <= event.start_frame < event.end_frame \
                        <= 100 + line_frames

    def test_拖满整行不再越界一帧(self, catalog):
        """审计反例：4 字行、动画时长=行时长时，最后一条事件原来会到 53cs。"""
        layout = layout_of("测试", 100, 115)
        events = build_events(layout, catalog.get("wave_in"), 15, FPS)

        assert max(event.end_frame for event in events) <= 115


class TestSpringTail:
    """§2.6-1：`spring_in` 末帧 1.0005 和 hold 的 1.0 有 0.0005 系统差。"""

    def test_弹簧末帧就是静止值(self, catalog):
        keys = catalog.get("spring_in").tracks["scale"]

        assert keys[-1].at == 1.0
        assert keys[-1].value == 1.0
