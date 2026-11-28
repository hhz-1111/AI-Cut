"""动画曲线求值 + ASS 标签生成。

重点盯四件事：
  1. 贝塞尔缓动真的在"弯"（不是线性），回弹能超过 1
  2. 每条动画展开成的事件数、时间窗、位置都对
  3. 逐字动画每个字的起步时间确实错开了
  4. 所有事件都落在这一行的播放窗口里（早出/晚出都是 bug）
"""

from fractions import Fraction
import re
from pathlib import Path

import pytest

from server.domain.subtitle.animation_curve import ease_progress, sample_points, sample_track
from server.domain.subtitle.animation_preset_io import load_catalog
from server.domain.subtitle.animation_presets import AnimationPreset, TrackKey
from server.domain.subtitle.animation_tags import (
    build_events,
    char_centers,
    make_layout,
)

FPS = Fraction(30, 1)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"
INK = 84.0
CENTER = (540.0, 1400.0)


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CONFIG)


def preset_of(catalog, key: str) -> AnimationPreset:
    return catalog.get(key)


def layout_of(text: str = "测试字幕", start: int = 100, end: int = 130):
    return make_layout(text, start, end, CENTER, INK)


class TestCurve:
    def test_不写缓动就是匀速(self):
        assert ease_progress(None, 0.3) == 0.3

    def test_线性贝塞尔还是线性(self):
        assert ease_progress((0.0, 0.0, 1.0, 1.0), 0.5) == pytest.approx(0.5, abs=1e-3)

    def test_先快后慢的曲线要弯(self):
        # 剪映"弹入"第一段：cubic-bezier(0,0,0.51,1)，中点已经走了约 79%
        assert ease_progress((0.0, 0.0, 0.51, 1.0), 0.5) > 0.7

    def test_回弹曲线会冲过1(self):
        # 波浪弹入第二段：y2 = 1.36，后段要超过 1
        assert ease_progress((0.37, 0.0, 0.48, 1.36), 0.75) > 1.0

    def test_关键帧取值并夹住两端(self):
        keys = (TrackKey(0.0, 0.0), TrackKey(1.0, 10.0))

        assert sample_track(keys, -0.5) == 0.0
        assert sample_track(keys, 0.5) == pytest.approx(5.0)
        assert sample_track(keys, 2.0) == 10.0

    def test_多段关键帧各用各的缓动(self):
        keys = (TrackKey(0.0, 0.0, (0.0, 0.0, 0.51, 1.0)),
                TrackKey(0.5, 10.0),
                TrackKey(1.0, 0.0))

        # 前段先快：0.25 处已经走了一半以上
        assert sample_track(keys, 0.25) > 5.0
        # 后段线性：0.75 处回到 5
        assert sample_track(keys, 0.75) == pytest.approx(5.0)

    def test_采样点首尾相接不重复(self):
        keys = (TrackKey(0.0, 0.0), TrackKey(1.0, 1.0))
        points = sample_points(keys, 3)

        assert len(points) == 4
        assert points[0][0] == 0.0
        assert points[-1][0] == 1.0


class TestCharCenters:
    def test_逐个字中心递增且整体居中(self):
        text = "测试字幕"
        centers = char_centers(text, 540.0, INK)

        assert len(centers) == len(text)
        assert list(centers) == sorted(centers)
        # 首尾关于中心对称
        assert centers[0] + centers[-1] == pytest.approx(1080.0)

    def test_单字就在中心(self):
        assert char_centers("字", 540.0, INK) == (540.0,)


class TestWholeLineEvents:
    def test_渐显_一条动画加一条保持(self, catalog):
        layout = layout_of()
        events = build_events(layout, preset_of(catalog, "fade_in"), 15, FPS)

        assert len(events) == 2
        first, hold = events
        assert (first.start_frame, first.end_frame) == (100, 115)
        assert first.tags.startswith("\\alpha&HFF&")     # 开始全透明
        assert "\\t(0,500,\\alpha&H00&)" in first.tags  # 15 帧 = 500 毫秒（不是厘秒！）
        assert hold.tags == ""
        assert (hold.start_frame, hold.end_frame) == (115, 130)

    def test_弹入_缩放先过冲到110再回100(self, catalog):
        tags = build_events(layout_of(), preset_of(catalog, "pop_in"), 15, FPS)[0].tags
        scales = [value / 100 for value in _fscy_values(tags)]

        assert tags.startswith("\\fscx0\\fscy0")
        # 曲线峰值 1.1 落在两帧之间，15 帧采样时测到 1.05~1.11 都算对（逐帧采样后取真值）
        assert 1.05 <= max(scales) <= 1.11
        assert scales[-1] == pytest.approx(1.0)

    def test_向上滑动_前几帧淡入并且从下面滑上来(self, catalog):
        events = build_events(layout_of(), preset_of(catalog, "slide_up"), 15, FPS)
        moves = [event.move for event in events if event.move]

        assert events[0].pos is None
        assert events[0].tags.startswith("\\alpha&HFF&")       # 起手先透明
        assert "\\t(0," in events[0].tags                      # 前面有一段淡入
        # 路径按曲线拆成几段（一段直线会把配置里的 ease 丢成匀速）
        assert len(moves) >= 2
        first, last = moves[0], moves[-1]
        assert (first[0], first[2]) == (540.0, 540.0)
        assert first[1] == pytest.approx(CENTER[1] + 0.9 * INK)   # 从下面 0.9 字高开始
        assert last[3] == pytest.approx(CENTER[1])                # 最后落回原位
        assert sum(move[5] for move in moves) == pytest.approx(500, abs=3)  # \move 的单位是毫秒

    def test_缩小II_十倍缩回并用透明度覆盖(self, catalog):
        tags = build_events(layout_of(), preset_of(catalog, "shrink_in_2"), 15, FPS)[0].tags

        assert tags.startswith("\\alpha&HFF&")
        assert "\\fscx1000\\fscy1000" in tags
        assert "\\fscx100\\fscy100" in tags

    def test_打字机_一个字一个字直接出现(self, catalog):
        layout = layout_of()
        events = build_events(layout, preset_of(catalog, "typewriter_1"), 15, FPS)

        assert [event.text for event in events] == list(layout.text)
        assert all(event.tags == "" for event in events)      # 不是擦除，是硬切出现
        starts = [event.start_frame for event in events]
        assert starts == sorted(starts) and starts[0] == layout.start_frame
        assert all(event.end_frame == layout.end_frame for event in events)

    def test_向上擦除_从下往上(self, catalog):
        clips = _clip_boxes(
            build_events(layout_of(), preset_of(catalog, "wipe_up"), 15, FPS)[0].tags)

        first, last = clips[0], clips[-1]
        assert first[3] - first[1] < 2        # 开始时几乎没露
        assert last[1] <= CENTER[1] - INK / 2  # 最后已经露到字框顶上
        assert last[3] >= CENTER[1] + INK / 2  # 下边界一直在


class TestPerCharEvents:
    def test_波浪弹入_每个字起步时间错开(self, catalog):
        layout = layout_of(text="测试字", start=100, end=190)
        events = build_events(layout, preset_of(catalog, "wave_in"), 60, FPS)
        starts = _first_starts(events)

        # 每字多段移动（按帧采样后拆折线）+ 一条保持
        assert len(events) > 9
        assert starts["试"] - starts["测"] == 15   # 0.5 × 60 帧摊到 3 个字
        assert starts["字"] - starts["测"] == 30

    def test_波浪弹入_每字先下再上再落回(self, catalog):
        events = build_events(layout_of(text="测", start=100, end=190),
                              preset_of(catalog, "wave_in"), 60, FPS)
        moves = [event.move for event in events if event.move]

        assert len(moves) > 2                     # 一段一段折线逼近曲线
        ys = [move[1] for move in moves] + [moves[-1][3]]
        assert ys[0] == pytest.approx(CENTER[1] + 0.3 * INK)     # 先往下
        assert min(ys) < CENTER[1] - 0.33 * INK                  # 再弹上去
        assert ys[-1] == pytest.approx(CENTER[1])                # 最后落回

    def test_跃进_从右下回到原位(self, catalog):
        events = build_events(layout_of(text="测", start=100, end=190),
                              preset_of(catalog, "leap_in"), 36, FPS)
        moves = [event.move for event in events if event.move]

        assert len(moves) >= 4                            # 5 个关键帧至少 4 段
        first = moves[0]
        assert first[0] > CENTER[0] + 0.5 * INK           # 从右边进来
        assert first[1] > CENTER[1]                       # 从下面开始
        assert moves[-1][3] == pytest.approx(CENTER[1])   # 最后落回原位

    def test_逐字事件都落在这一行时间窗里(self, catalog):
        layout = layout_of(text="测试字幕真好看", start=100, end=220)

        for key in ("wave_in", "leap_in"):
            events = build_events(layout, preset_of(catalog, key), 60, FPS)
            for event in events:
                assert event.start_frame >= layout.start_frame
                assert event.end_frame <= layout.end_frame

    def test_同一个字的事件首尾相接(self, catalog):
        events = build_events(layout_of(text="测试", start=100, end=190),
                              preset_of(catalog, "wave_in"), 60, FPS)

        for char in ("测", "试"):
            spans = sorted((event.start_frame, event.end_frame)
                           for event in events if event.text == char)
            for before, after in zip(spans, spans[1:]):
                assert before[1] == after[0]


class TestNewPresets:
    def test_弹簧_缩放冲过头再回来(self, catalog):
        # 用 1 秒（30 帧）采样：峰值才落得进独立关键帧
        tags = build_events(layout_of(), preset_of(catalog, "spring_in"), 30, FPS)[0].tags

        assert "\\fscx13" in tags           # 1.32~1.37 倍的过冲
        assert "\\fscy88" in tags           # 回弹到 0.88 再回去

    def test_金粉飘落_导出用剪映贴图_逐字淡入(self, catalog):
        events = build_events(layout_of(), preset_of(catalog, "gold_in"), 60, FPS)
        text = [event for event in events if event.layer == 1]
        glow = [event for event in events if event.layer == 0]

        assert all(not event.raw for event in events)   # 矢量粒子/光头不再生成
        assert len(text) == len(layout_of().text)
        assert all("\\alpha&HFF&\\t(" in event.tags for event in text)
        assert glow and all("\\blur" in event.tags for event in glow)  # 字后面有光晕

    def test_冰雪飘落_导出用剪映贴图_逐字淡入(self, catalog):
        events = build_events(layout_of(), preset_of(catalog, "snow_in"), 45, FPS)
        text = [event for event in events if event.layer == 1]
        glow = [event for event in events if event.layer == 0]

        assert all(not event.raw for event in events)
        assert len(text) == len(layout_of().text)
        assert all("\\blur" in event.tags for event in text)   # 先糊后清
        assert glow


def _clip_boxes(tags: str) -> list[tuple[int, int, int, int]]:
    """从标签串里取出所有 \\clip(...) 的矩形。"""
    boxes = []
    for chunk in tags.split("\\clip(")[1:]:
        numbers = chunk.split(")")[0].split(",")
        boxes.append(tuple(int(item) for item in numbers))  # type: ignore[arg-type]
    return boxes


def _fscy_values(tags: str) -> list[int]:
    """从标签串里取出所有 \\fscy 的百分比（含起手那个）。"""
    return [int(item) for item in re.findall(r"\\fscy(-?\d+)", tags)]


def _first_starts(events) -> dict[str, int]:
    """每个字最早一条事件的起始帧。"""
    starts: dict[str, int] = {}
    for event in events:
        starts[event.text] = min(starts.get(event.text, event.start_frame),
                                 event.start_frame)
    return starts
