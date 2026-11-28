"""花字行的几何位置（预览和出片共用这一份，所以必须单独测）。"""

from server.domain.render.huazi_layout import huazi_overlays, huazi_placements
from server.domain.subtitle import (
    HuaziCatalog,
    HuaziLayer,
    HuaziStyle,
    SubtitleLine,
    SubtitleStyle,
)

CANVAS = (720, 1280)
STYLE = SubtitleStyle()


def catalog() -> HuaziCatalog:
    style = HuaziStyle(
        id="blue_red", name="蓝底红底", kind="sdf", font="特黑体",
        layers=(HuaziLayer(0.0, (0.0, 0.0), "#F8F8FC"),))
    return HuaziCatalog(styles=(style,))


def line(index: int, start: int, end: int, style_id: str = "blue_red") -> SubtitleLine:
    style = catalog().get(style_id)
    return SubtitleLine(start_frame=start, end_frame=end, text="今天这个价格",
                        huazi=style)


def test_只有绑了花字的行才算():
    lines = [line(0, 0, 60), SubtitleLine(start_frame=60, end_frame=120, text="普通字幕")]

    placements = huazi_placements(lines, STYLE, CANVAS)

    assert len(placements) == 1
    assert placements[0].text == "今天这个价格"


def test_位置和字高跟普通字幕一套换算():
    style = SubtitleStyle()
    placements = huazi_placements([line(0, 0, 60)], style, CANVAS)

    expected_x, expected_y = style.scaled_values(CANVAS)[4], style.scaled_values(CANVAS)[5]
    assert placements[0].x == expected_x
    assert placements[0].y == expected_y
    assert placements[0].ink_height == style.ink_height_at(CANVAS)


def test_逐行覆盖了字号_花字跟着变小():
    small = SubtitleStyle(size=42)
    line_small = SubtitleLine(start_frame=0, end_frame=60, text="小字",
                              style=small, huazi=catalog().get("blue_red"))

    placement = huazi_placements([line_small], STYLE, CANVAS)[0]

    assert placement.ink_height == small.ink_height_at(CANVAS)
    assert placement.ink_height < STYLE.ink_height_at(CANVAS)


def test_施工单条目带画布尺寸和帧区间():
    specs = huazi_overlays([line(0, 30, 90)], STYLE, CANVAS)

    assert specs[0].id == "huazi_0"
    assert specs[0].start_frame == 30
    assert specs[0].end_frame == 90
    assert (specs[0].canvas_w, specs[0].canvas_h) == CANVAS


def test_每行一条_互不覆盖():
    specs = huazi_overlays([line(0, 0, 30), line(1, 30, 60)], STYLE, CANVAS)

    assert [spec.id for spec in specs] == ["huazi_0", "huazi_1"]
    assert [spec.start_frame for spec in specs] == [0, 30]
