"""量测：文字掩码（合成图，不用 ffmpeg）+ 字宽/字距回归 + 真渲一条闭环。"""

import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from server.domain.subtitle import SubtitleLine, SubtitleStyleSpec, build
from server.infra.media import find_ffmpeg
from server.infra.render.fonts import prepare_fonts
from server.infra.subtitle import style_measure as sm
from server.infra.subtitle import text_mask as tm

ROOT = Path(__file__).resolve().parents[1]
CANVAS = (720, 1280)


def options():  # noqa: D103 —— 默认阈值，测试里一改就是两处
    return sm.MeasureOptions.from_dict({})


def frame_with_bars(color=(255, 255, 255), count=4, width=40, height=60,
                    gap=30, top=900, left=100, background=(100, 100, 100),
                    border=(0, 0, 0), border_px=0) -> np.ndarray:
    """画几根"竖条"当字：columns 不连在一起，跟真字一样能切出笔画段。"""
    image = np.zeros((CANVAS[1], CANVAS[0], 3), dtype=np.uint8)
    image[:, :] = background
    for index in range(count):
        x0 = left + index * (width + gap)
        if border_px:
            image[top - border_px:top + height + border_px,
                  x0 - border_px:x0 + width + border_px] = border
        image[top:top + height, x0:x0 + width] = color
    return image


class TestFindTextMask:
    def test_找到白字的位置和字高(self):
        found = tm.find_text_mask(frame_with_bars(), options())

        assert found is not None
        assert found.color == pytest.approx((255, 255, 255), abs=3)
        assert found.height == pytest.approx(60, abs=2)
        # 竖条 900~959，中心 929.5；换成相对高度就是 0.726
        assert found.center[1] / CANVAS[1] == pytest.approx(0.726, abs=0.02)
        assert len(found.runs) == 4

    def test_找到黄色字(self):
        found = tm.find_text_mask(
            frame_with_bars(color=(255, 212, 0)), options())

        assert found is not None
        assert found.color[0] > 220 and found.color[1] > 180 and found.color[2] < 60

    def test_认出黑描边(self):
        found = tm.find_text_mask(
            frame_with_bars(border_px=5), options())

        assert found is not None
        assert found.outline_color is not None
        assert max(found.outline_color) < 60

    def test_没有字返回_None(self):
        blank = frame_with_bars(count=0)
        assert tm.find_text_mask(blank, options()) is None

    def test_花屏噪声不当成字幕(self):
        """随机彩色像素：到处是点，切不出稳定的"一行字"。"""
        rng = np.random.default_rng(7)
        noise = rng.integers(0, 255, (CANVAS[1], CANVAS[0], 3), dtype=np.uint8)
        noise[CANVAS[1] // 2:, :] = (100, 100, 100)
        assert tm.find_text_mask(noise, options()) is None


def layout_sample(chars: int, *, target_scale=1.1, spacing_pct=0.5,
                  glyph=60.0, advance=64.0, ref_height=70.0, ink_height=66.0):
    """按量测里那套公式造一行样本，反过来看回归能不能解对。"""
    target_height = ink_height * 1.02
    height_ratio = target_height / ref_height
    glyph_ref = glyph
    glyph_target = glyph_ref * target_scale * height_ratio
    advance_corr = advance * height_ratio
    glyph_corr = glyph_ref * height_ratio
    ref_width = glyph_corr + (chars - 1) * advance_corr
    visual = target_scale * spacing_pct / 100 * CANVAS[1]
    target_width = target_scale * ref_width + visual * (chars - 1)
    return {"chars": chars, "ref_height": ref_height, "target_height": target_height,
            "glyph_width": glyph_target, "ref_glyph": glyph_ref,
            "ref_width": ref_width, "target_width": target_width}


class TestLayout:
    def test_解出字宽和字距(self):
        samples = [layout_sample(chars) for chars in (4, 6, 9)]

        got = sm._layout(samples, CANVAS[1], options())

        assert got["width_scale"] == pytest.approx(1.1, abs=0.01)
        assert got["letter_spacing_pct"] == pytest.approx(0.5, abs=0.05)
        assert got["fit"] > 0.8

    def test_样本太少只解字宽_字距记零(self):
        samples = [layout_sample(chars, target_scale=1.0, spacing_pct=0.0)
                   for chars in (4,)]

        got = sm._layout(samples, CANVAS[1], options())

        assert got["letter_spacing_pct"] == 0.0
        assert got["width_scale"] == pytest.approx(1.0, abs=0.03)

    def test_离群行会被踢掉(self):
        good = [layout_sample(chars) for chars in (4, 5, 6)]
        bad = layout_sample(7)
        bad["glyph_width"] *= 2.5

        accepted, dropped = sm._robust(
            [dict(item, **{"implied_scale": sm._sample_scale(item)}) for item in good + [bad]],
            options())

        assert len(accepted) == 3
        assert len(dropped) == 1
        assert dropped[0]["chars"] == 7


@pytest.mark.render
def test_真渲一条已知样式的片子再量回来(encoder):
    """用产品自己的 ASS 管线造片子，再量一遍：高度/颜色/字宽/字距都要对得上。"""
    texts = ["运动没选", "努力白费", "学起来吧", "跟我一起"]
    spec = SubtitleStyleSpec(font="特黑体", size_pct=5.0, bold=True,
                             color="#FFD400", outline_color="#000000",
                             outline_pct=0.4297, position_x=0.5, position_y=0.75,
                             width_scale=1.1, letter_spacing_pct=0.5)
    workdir = Path(tempfile.mkdtemp(prefix="style_measure_test_"))
    fonts = prepare_fonts(workdir, ROOT / "assets" / "fonts")
    lines = [SubtitleLine(start_frame=index * 20, end_frame=(index + 1) * 20,
                          text=text) for index, text in enumerate(texts)]
    build(lines, spec.to_style(CANVAS), CANVAS, Fraction(30, 1)).save(workdir / "sub.ass")
    video = workdir / "source.mp4"
    subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"color=c=0x404040:s=720x1280:r=30:d={len(texts)}",
         "-vf", f"ass=sub.ass:fontsdir={fonts}", *encoder.args, str(video)],
        check=True, cwd=workdir)

    samples = [{"start_frame": 2 + index * 20, "end_frame": 18 + index * 20,
                "text": text} for index, text in enumerate(texts)]
    got = sm.measure_style(video, samples, fonts_dir=ROOT / "assets" / "fonts",
                           options={})

    assert got["confidence"] > 0.5
    assert len(got["samples"]) >= 3
    assert got["width_scale"] == pytest.approx(1.1, abs=0.08)
    assert got["letter_spacing_pct"] == pytest.approx(0.5, abs=0.25)
    first = got["samples"][0]
    assert first["size_pct"] == pytest.approx(5.0, abs=0.4)
    assert first["position_y"] == pytest.approx(0.75, abs=0.02)
    red, green, blue = (int(first["color"][i:i + 2], 16) for i in (1, 3, 5))
    assert red > 200 and green > 170 and blue < 120


def _render_mixed_style_video(encoder, texts, specs) -> Path:
    """造一条"每行样式都不同"的片子，返回视频路径。"""
    workdir = Path(tempfile.mkdtemp(prefix="style_lines_test_"))
    fonts = prepare_fonts(workdir, ROOT / "assets" / "fonts")
    lines = [SubtitleLine(start_frame=index * 20, end_frame=(index + 1) * 20,
                          text=text, style=spec.to_style(CANVAS))
             for index, (text, spec) in enumerate(zip(texts, specs))]
    build(lines, specs[0].to_style(CANVAS), CANVAS, Fraction(30, 1)) \
        .save(workdir / "sub.ass")
    video = workdir / "source.mp4"
    subprocess.run(
        [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"color=c=0x404040:s=720x1280:r=30:d={len(texts)}",
         "-vf", f"ass=sub.ass:fontsdir={fonts}", *encoder.args, str(video)],
        check=True, cwd=workdir)
    return video


@pytest.mark.render
def test_逐行量测_一条片子里三种样式都能分开(encoder):
    """原片是混合样式时，每行的字号/颜色/描边色要各量各的（不能回成一套）。"""
    from server.infra.subtitle import measure_lines

    specs = [
        SubtitleStyleSpec(font="特黑体", size_pct=4.5, color="#FBDD03",
                          outline_color="#000000", outline_pct=0.4297,
                          position_x=0.5, position_y=0.72),
        SubtitleStyleSpec(font="特黑体", size_pct=6.7, color="#FFFFFF",
                          outline_color="#000000", outline_pct=0.4297,
                          position_x=0.5, position_y=0.72),
        SubtitleStyleSpec(font="特黑体", size_pct=5.88, color="#FFFFFF",
                          outline_color="#F91739", outline_pct=0.4297,
                          position_x=0.5, position_y=0.72),
    ]
    texts = ["可以激活深层", "拿起手机", "四肢的顽固肉肉"]
    video = _render_mixed_style_video(encoder, texts, specs)
    samples = [{"start_frame": 2 + index * 20, "end_frame": 18 + index * 20,
                "text": text} for index, text in enumerate(texts)]
    got = measure_lines(video, samples, fonts_dir=ROOT / "assets" / "fonts",
                        options={})

    assert got["confidence"] > 0.5
    rows = {row["text"]: row for row in got["samples"]}
    assert rows["可以激活深层"]["size_pct"] == pytest.approx(4.5, abs=0.35)
    assert rows["拿起手机"]["size_pct"] == pytest.approx(6.7, abs=0.45)
    assert rows["拿起手机"]["color"][1:3] != rows["可以激活深层"]["color"][1:3]
    red_edge = rows["四肢的顽固肉肉"]
    assert red_edge["size_pct"] == pytest.approx(5.88, abs=0.4)
    assert int(red_edge["outline_color"][1:3], 16) > 180

class TestStableFrames:
    """动画中间帧不能拿来量：高/宽/色任何一项跳变都不算稳定帧。"""

    def test_稳定帧取离字幕中间最近的(self):
        from server.infra.subtitle.line_rows import stable_of as _stable_of

        rows = [
            {"probe_frame": 100, "ink_height": 60, "ink_width": 400, "color": "#FFFFFF"},
            {"probe_frame": 110, "ink_height": 61, "ink_width": 401, "color": "#FEFEFE"},
            {"probe_frame": 130, "ink_height": 62, "ink_width": 402, "color": "#FFFFFF"},
        ]
        target = {"start_frame": 95, "end_frame": 135}
        chosen = _stable_of(rows, target, options())

        assert chosen["probe_frame"] == 110

    def test_颜色跳变不算稳定(self):
        from server.infra.subtitle.line_rows import stable_of as _stable_of

        rows = [
            {"probe_frame": 100, "ink_height": 60, "ink_width": 400,
             "color": "#F69DC2"},
            {"probe_frame": 110, "ink_height": 60, "ink_width": 400,
             "color": "#F69DC2"},
            {"probe_frame": 130, "ink_height": 60, "ink_width": 400,
             "color": "#FBDD03"},
        ]
        assert _stable_of(rows, {"start_frame": 95, "end_frame": 140},
                          options())["color"] == "#F69DC2"

    def test_高度跳变没有稳定帧就不给(self):
        from server.infra.subtitle.line_rows import stable_of as _stable_of

        rows = [
            {"probe_frame": 100, "ink_height": 78, "ink_width": 570,
             "color": "#FDFCFB"},
            {"probe_frame": 110, "ink_height": 103, "ink_width": 569,
             "color": "#FDFCFB"},
            {"probe_frame": 130, "ink_height": 111, "ink_width": 434,
             "color": "#C8D6E9"},
        ]
        assert _stable_of(rows, {"start_frame": 95, "end_frame": 140},
                          options()) is None

    def test_抽帧夹在结尾前两帧内且短字幕也有两帧(self):
        from server.infra.subtitle.line_rows import probe_frames as _probe_frames

        frames = _probe_frames(100, 112, options())
        assert len(frames) >= 2
        assert max(frames) <= 110
        short = _probe_frames(100, 104, options())
        assert len(short) >= 2 and max(short) <= 102

    def test_字宽字距越界视为动画帧(self):
        from server.infra.subtitle.line_measure import _shape_ok

        good = {"target_width": 420, "ref_width": 520, "chars": 8}
        assert _shape_ok(good, CANVAS[1], options())
        wide = {"target_width": 800, "ref_width": 480, "chars": 8}
        assert not _shape_ok(wide, CANVAS[1], options())
