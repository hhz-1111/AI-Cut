"""带动画的行 + 整行特效文字层的逐字高亮（审计 P1-4）。

以前带动画的行直接 `escape_text` 整行文本，`highlight`（选字颜色/描边色/字号/
选字花字透明）全部失效；两条入口（ASS 动画事件、整行特效的文字层）都要走
`rich_markup`，否则同一行"绑不绑动画"呈现两个样。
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
from server.infra.render import effect_text
from server.infra.render.effect_chars import EffectTextLayers
from server.domain.render.effect_models import RowEffectSpec

FPS = Fraction(30, 1)
CANVAS = (720, 1280)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"
STYLE = SubtitleStyle(font="思源黑体", x=360, y=900)
TEXT = "默认文本"
HIGHLIGHT = ({"start": 0, "end": 2, "color": "#FF0000",
              "outline_color": "#00FF00", "size_pct": 8.0},)


def rows_of(line, catalog) -> list[str]:
    content = build([line], STYLE, CANVAS, FPS, catalog).content
    return [row for row in content.splitlines() if row.startswith("Dialogue: 1,")]


def animated(line, catalog, preset="fade_in") -> list[str]:
    return rows_of(SubtitleLine(line.start_frame, line.end_frame, line.text,
                                style=line.style, highlight=line.highlight,
                                animation=AnimationSpec(preset=preset, frames=15)),
                   catalog)


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CONFIG)


class TestAnimatedRichMarkup:
    def test_带动画行也逐字上色(self, catalog):
        rows = animated(SubtitleLine(0, 60, TEXT, highlight=HIGHLIGHT), catalog)

        assert any("\\c&H000000FF" in row for row in rows)   # 红（BGR）
        assert any("\\3c&H0000FF00" in row for row in rows)  # 绿描边
        # 选字字号要按**这一行的字体**换算成 Fontsize（8% × 1280 = 102.4px 墨迹高）：
        # 思源黑体比特黑体高 1.5%，Fontsize 是 169 不是旧的 172（2.6 字号口径）。
        from server.domain.subtitle.fonts import ink_ratio_of
        expected = round(8.0 / 100 * CANVAS[1] / ink_ratio_of(STYLE.font))
        assert any(f"\\fs{expected}" in row for row in rows)

    def test_静态和动画面_同一个字的标签一致(self, catalog):
        static = rows_of(SubtitleLine(0, 60, TEXT, highlight=HIGHLIGHT), catalog)
        motion = animated(SubtitleLine(0, 60, TEXT, highlight=HIGHLIGHT), catalog)
        first_char = [row for row in motion if "默" in row][0]
        static_row = [row for row in static if "默" in row][0]

        for tag in ("\\c&H000000FF", "\\3c&H0000FF00", "\\fs"):
            assert tag in first_char
            assert tag in static_row

    def test_选字花字的字在动画行里仍然透明(self, catalog):
        line = SubtitleLine(0, 60, TEXT,
                            highlight=({"start": 0, "end": 2, "hidden": True},))
        rows = animated(line, catalog)

        # 被花字接管的两个字要带 \alpha&HFF&（整行动画事件里按字插标签）
        hidden = [row for row in rows if "默认" in row]
        assert hidden and all("\\alpha&HFF&" in row for row in hidden)

    def test_逐字动画行的每个字带自己的颜色(self, catalog):
        rows = animated(SubtitleLine(0, 90, TEXT, highlight=HIGHLIGHT), catalog,
                        preset="wave_in")
        colored = [row for row in rows if "\\c&H000000FF" in row]

        assert colored
        assert all("\\c&H000000FF" in row for row in colored
                   if row.rstrip().endswith(("默", "认")))


class TestEffectTextRichMarkup:
    """整行特效（金粉/冰雪）的文字层也要吃逐字覆盖。"""

    def test_整行文字层带逐字颜色(self):
        text = effect_text._line_text(TEXT, STYLE, CANVAS, HIGHLIGHT)

        assert "\\c&H000000FF" in text
        assert "\\3c&H0000FF00" in text

    def test_逐字文字层每帧只露一个字_但保留自己的颜色(self):
        events = effect_text._char_events(TEXT, STYLE, CANVAS, HIGHLIGHT)

        assert len(events) == len(TEXT)
        first = events[0][2]
        assert "\\c&H000000FF" in first          # 第一个字是红色
        assert "\\alpha&HFF&" in first           # 后面的字都被设成透明
        # 透明的状态会一直挂着，直到再遇到可见字才写回 \alpha&H00&
        second = events[1][2]
        assert "\\alpha&H00&" in second

    def test_高亮变了缓存指纹就变(self):
        other = ({"start": 2, "end": 3, "color": "#FF0000"},)

        assert effect_text.highlights_key(HIGHLIGHT) != effect_text.highlights_key(other)

    def test_特效文字层把高亮传给栅格器(self):
        class _Recorder:
            def __init__(self):
                self.calls = []

            def whole_line(self, text, style, canvas, highlight=()):
                self.calls.append(("line", highlight))
                return None

            def per_char(self, text, style, canvas, highlight=()):
                self.calls.append(("chars", highlight))
                return None

        recorder = _Recorder()
        layers = EffectTextLayers(recorder)
        spec = RowEffectSpec(
            id="fx", effect_id="gold", text=TEXT, start_frame=0, end_frame=60,
            anim_frames=15, canvas_w=CANVAS[0], canvas_h=CANVAS[1], style=STYLE,
            x=360, y=900, ink_height=56.0,
            highlight=(dict(HIGHLIGHT[0]),))

        assert layers.gold_text(spec) is None
        layers.snow_text(spec, {"letters": {"window": 0.5, "last_start": 0.7,
                                            "alpha_curve_object": _Curve(),
                                            "rotate_deg": 0.0,
                                            "move_ratio": 0.1}},
                         0.0)
        assert recorder.calls[0] == ("line", spec.highlight)
        assert recorder.calls[1] == ("chars", spec.highlight)


class TestEffectTextLineStyle:
    """P1-2：整行特效的文字层也要带逐行样式（它用 build_style_line 画，不是另起一套）。"""

    def test_特效行的文字层样式来自逐行覆盖(self):
        from server.domain.render.effect_layout import row_effect_specs
        from server.domain.subtitle.animation_spec import AnimationSpec
        from server.domain.subtitle.ass_writer import build_style_line
        from server.domain.render.subtitle_track import _override_style

        style = _override_style(STYLE, {"font": "OPPO Sans H", "bold": False,
                                        "outline_pct": 1.0}, CANVAS)
        line = SubtitleLine(0, 60, TEXT, style=style,
                            animation=AnimationSpec(preset="gold_in", frames=15,
                                                    effect="gold"))
        spec = row_effect_specs([line], STYLE, CANVAS)[0]
        fields = build_style_line(spec.style, CANVAS).split(",")

        assert "OPPOSans H" in fields[1]        # 字体内部名
        assert fields[7] == "0"                 # bold=False
        assert fields[16] == "12.8"             # 描边 1% × 1280


class _Curve:
    """snow_motions 需要的曲线替身：返回 100 表示 alpha 直接满。"""

    all_frame = 1

    def value(self, progress: float) -> float:
        return 100.0
