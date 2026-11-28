"""逐行描边 / 选字花字 / 选字描边的后端契约。"""

from server.domain.render.huazi_layout import huazi_overlays, huazi_placements
from server.domain.render.subtitle_track import (
    _highlight_of,
    _huazi_ranges_of,
    _override_style,
)
from server.domain.subtitle import (
    HuaziCatalog,
    HuaziLayer,
    HuaziStyle,
    SubtitleLine,
    SubtitleStyle,
)
from server.domain.subtitle.ass_text import rich_markup

CANVAS = (720, 1280)
STYLE = SubtitleStyle()


def catalog() -> HuaziCatalog:
    style = HuaziStyle(id="blue_red", name="蓝底红字", kind="sdf", font="特黑体",
                       layers=(HuaziLayer(0.0, (0.0, 0.0), "#F8F8FC"),))
    return HuaziCatalog(styles=(style,))


def resolver(raw):
    if not isinstance(raw, dict) or not raw.get("huazi"):
        return None
    try:
        return catalog().get(str(raw["huazi"].get("style")))
    except ValueError:
        return None


def test_逐行描边粗细写进_style_override():
    style = _override_style(STYLE, {"outline_pct": 1.0}, CANVAS)

    assert style is not None
    assert style.outline_width > STYLE.outline_width
    # 1% 参考画布高度（1920）→ 19.2px
    assert abs(style.outline_width - 19.2) < 0.01


def test_highlight_里的花字会标成隐藏():
    raw = [{"start": 0, "end": 2, "huazi": {"style": "blue_red"}}]

    highlights = _highlight_of(raw, resolver)
    ranges = _huazi_ranges_of(raw, resolver)

    assert highlights[0]["hidden"] is True
    assert ranges[0]["start"] == 0 and ranges[0]["end"] == 2
    assert ranges[0]["huazi"].id == "blue_red"


def test_没有花字表时不隐藏_正常显示文字():
    raw = [{"start": 0, "end": 2, "huazi": {"style": "blue_red"}}]

    assert "hidden" not in _highlight_of(raw, None)[0]
    assert _huazi_ranges_of(raw, None) == ()


def test_ASS_选中的字透明_后面的字恢复不透明():
    line = SubtitleLine(start_frame=0, end_frame=30, text="AB中文",
                        highlight=({"start": 0, "end": 2, "hidden": True},))

    markup = rich_markup("AB中文", line, STYLE)

    assert "\\alpha&HFF&" in markup
    assert "\\alpha&H00&" in markup


def test_选中一段字的花字位置在字中间():
    style = catalog().get("blue_red")
    line = SubtitleLine(start_frame=0, end_frame=30, text="今天这个价格",
                        huazi_ranges=({"start": 0, "end": 2, "huazi": style},))

    placements = huazi_placements([line], STYLE, CANVAS)

    assert len(placements) == 1
    assert placements[0].text == "今天"
    line_x = STYLE.center_at(CANVAS)[0]
    assert placements[0].x < line_x


def test_选中后半句的花字在右半边():
    style = catalog().get("blue_red")
    line = SubtitleLine(start_frame=0, end_frame=30, text="今天这个价格",
                        huazi_ranges=({"start": 4, "end": 6, "huazi": style},))

    placement = huazi_placements([line], STYLE, CANVAS)[0]

    assert placement.text == "价格"
    assert placement.x > STYLE.center_at(CANVAS)[0]


def test_范围花字也生成施工单条目():
    style = catalog().get("blue_red")
    line = SubtitleLine(start_frame=10, end_frame=40, text="今天这个价格",
                        huazi_ranges=({"start": 0, "end": 2, "huazi": style},))

    specs = huazi_overlays([line], STYLE, CANVAS)

    assert len(specs) == 1
    assert specs[0].text == "今天"
    assert (specs[0].start_frame, specs[0].end_frame) == (10, 40)


def test_整行花字优先_范围花字被忽略():
    style = catalog().get("blue_red")
    line = SubtitleLine(start_frame=0, end_frame=30, text="今天这个价格",
                        huazi=style,
                        huazi_ranges=({"start": 0, "end": 2, "huazi": style},))

    placements = huazi_placements([line], STYLE, CANVAS)

    assert len(placements) == 1
    assert placements[0].text == "今天这个价格"


def test_整行花字里换两个字的样式_按段拆开():
    blue = catalog().get("blue_red")
    yellow = HuaziStyle(id="yellow", name="黄字", kind="sdf", font="特黑体",
                        layers=(HuaziLayer(0.0, (0.0, 0.0), "#FFD400"),))
    line = SubtitleLine(start_frame=0, end_frame=30, text="今天这个价格", huazi=blue,
                        huazi_ranges=({"start": 0, "end": 2, "huazi": yellow},))

    placements = huazi_placements([line], STYLE, CANVAS)

    by_style = {item.style_id: item.text for item in placements}
    assert by_style["yellow"] == "今天"
    assert by_style["blue_red"] == "这个价格"


def test_选字字号写进行内_fs_并恢复():
    line = SubtitleLine(start_frame=0, end_frame=30, text="AB中文",
                        highlight=({"start": 0, "end": 2, "size_pct": 3.0},))
    base = STYLE.scaled_values(CANVAS)[0]

    markup = rich_markup("AB中文", line, STYLE, canvas=CANVAS, base_font_size=base)

    assert "\\fs" in markup
    assert markup.count("\\fs") >= 2  # 进区间一次、出区间恢复一次


def test_选字花字跟随选字字号():
    style = catalog().get("blue_red")
    line = SubtitleLine(start_frame=0, end_frame=30, text="今天这个价格",
                        huazi_ranges=({"start": 0, "end": 2, "huazi": style,
                                       "size_pct": 3.0},))

    placement = huazi_placements([line], STYLE, CANVAS)[0]

    assert abs(placement.ink_height - 3.0 / 100 * CANVAS[1]) < 0.01


def test_逐行字体覆盖():
    style = _override_style(STYLE, {"font": "OPPO Sans H"}, CANVAS)

    assert style is not None and style.font == "OPPO Sans H"


def test_有真实字体宽度时位置按字宽算():
    style = catalog().get("blue_red")
    line = SubtitleLine(start_frame=0, end_frame=30, text="A中B文",
                        huazi_ranges=({"start": 0, "end": 2, "huazi": style},))

    wide = huazi_placements([line], STYLE, CANVAS,
                            advance_of=lambda label, text: len(text) * 1.2)[0]
    narrow = huazi_placements([line], STYLE, CANVAS,
                              advance_of=lambda label, text: len(text) * 0.2)[0]

    assert wide.text == narrow.text == "A中"
    assert wide.x != narrow.x


def test_前面的字放大后_后面的花字跟着右移():
    style = catalog().get("blue_red")
    text = "A中B文"
    base = SubtitleLine(start_frame=0, end_frame=30, text=text,
                        huazi_ranges=({"start": 0, "end": 2, "huazi": style},))
    big = SubtitleLine(start_frame=0, end_frame=30, text=text,
                       huazi_ranges=(
                           {"start": 0, "end": 2, "huazi": style, "size_pct": 6.0},
                           {"start": 2, "end": 4, "huazi": style},
                       ))
    base_x = huazi_placements([base], STYLE, CANVAS)[-1].x
    big_x = huazi_placements([big], STYLE, CANVAS)[-1].x

    assert big_x > base_x
