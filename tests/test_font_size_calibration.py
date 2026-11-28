"""字号口径（2.6 / D8）：按字体标定 + ASS/花字 PNG 对拍 + 预览出片同一条规则。

三件事各守一块：

1. **按字体标定**：以前全库只有「特黑体 Fontsize 94 → 墨迹高 56」一个锚点，
   换字体（OPPO Sans 五档等）整片字幕会跳大小。现在每个字体带一个
   「墨迹高/Fontsize」系数（`fonts.FontChoice.ink_ratio`），`ass_font_size` 按字体取；
   特黑体仍是 56/94，老工程画面一个字不变。
2. **跨链路对拍**：同一行、同字号，ASS（libass）与花字 PNG（花字栅格器）量出来的
   可见墨迹高差 ≤3%，而且两边都要接近「名义墨迹高 × RENDERED_INK_RATIO」。
   只比**字形墨迹高**：花字用一个只有纯填充层的样式，避免描边/阴影/发光把包围盒撑大。
3. **预览/出片同一条规则**：逐行 `style_override` 要不要生效，只看
   `subtitle_track.subtitle_lines_of` 按 `style_source.kind` 的那一条判断；
   预览接口（preview.ass）不再有自己的一套过滤。

渲染对拍用例带 `render` 标记：机器上没 ffmpeg 时 conftest 会整条跳过。
"""

from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.domain.subtitle import SubtitleLine, SubtitleStyle, build
from server.domain.subtitle.ass_text import rich_markup
from server.domain.subtitle.fonts import (
    TEHEI_INK_RATIO,
    ink_ratio_of,
    selectable_fonts,
)
from server.domain.subtitle.metrics import (
    RENDERED_INK_RATIO,
    ass_font_size,
    rendered_ink_height,
)
from server.domain.subtitle.style_spec import SubtitleStyleSpec
from server.domain.render.subtitle_track import subtitle_lines_of

REPO_ROOT = Path(__file__).resolve().parents[1]
CANVAS = (1080, 1920)
FPS = Fraction(30)
#: 采样字号：默认样式的 4.375% × 1920。
DEFAULT_SIZE_PCT = 4.375
#: 标定参考句：和 metrics._ANCHOR 的 56/94 是同一句话，比例才可比。
REFERENCE_TEXT = "告别粗壮的大妈身材"
#: 墨迹高测量阈值（0~255）：≈50% 覆盖，抗锯齿过渡带不算墨迹。
#: 两套渲染都用它，口径一致才有可比性（阈值越低越容易被 AA 撑大 1~2px）。
INK_THRESHOLD = 128


def style_of(font: str = "特黑体") -> SubtitleStyle:
    return SubtitleStyleSpec(font=font, size_pct=DEFAULT_SIZE_PCT).to_style(CANVAS)


class TestPerFontAccent:
    """每个字体的「墨迹高/字号」系数与 ASS 字号换算。"""

    def test_特黑体锚点一个像素都没变(self):
        """换字体标定不能把默认字体的画面改掉（旧成片默认字体零变化）。"""
        assert ass_font_size(56) == pytest.approx(94.0)
        assert ass_font_size(84) == pytest.approx(141.0)

    def test_每个可选字体都有实测系数(self):
        ratios = {choice.label: choice.ink_ratio for choice in selectable_fonts()}
        assert set(ratios) == {
            "特黑体", "思源黑体",
            "OPPO Sans L", "OPPO Sans R", "OPPO Sans M", "OPPO Sans B", "OPPO Sans H",
        }
        assert ratios["特黑体"] == pytest.approx(TEHEI_INK_RATIO)
        # 思源黑体和特黑体同高（实测一致），只差字重
        assert ratios["思源黑体"] == pytest.approx(TEHEI_INK_RATIO, rel=0.02)
        # OPPO 字重越大，同一个 Fontsize 墨迹越高 → 系数单调递增且都高于特黑体
        weights = [ratios["OPPO Sans " + suffix] for suffix in "LRMBH"]
        assert weights == sorted(weights)
        assert all(ratio > TEHEI_INK_RATIO for ratio in weights)

    @pytest.mark.parametrize("font", [choice.label for choice in selectable_fonts()])
    def test_工程样式字号按字体取系数(self, font):
        style = SubtitleStyleSpec(font=font).to_style(CANVAS)
        expected = round(84 / ink_ratio_of(font))  # 4.375% × 1920 = 84px 墨迹高

        assert style.scaled_values(CANVAS)[0] == expected

    def test_没登记的字体退回特黑体锚点(self):
        """字由那批商用字体没有实测文件，不能瞎猜系数把字拉大拉小。"""
        assert ink_ratio_of("没这个字体") == pytest.approx(TEHEI_INK_RATIO)
        assert ink_ratio_of(None) == pytest.approx(TEHEI_INK_RATIO)
        assert ink_ratio_of("OPPOSans H") == pytest.approx(ink_ratio_of("OPPO Sans H"))

    @pytest.mark.parametrize("font", ["特黑体", "OPPO Sans H"])
    def test_选字字号也按字体换算(self, font):
        line = SubtitleLine(
            start_frame=0, end_frame=30, text="国A",
            highlight=({"start": 0, "end": 1, "size_pct": 6.0},))
        markup = rich_markup(
            "国A", line, SubtitleStyle(font=font), canvas=CANVAS,
            base_font_size=ass_font_size(84, font))
        expected = round(6.0 / 100 * 1920 / ink_ratio_of(font))

        assert f"\\fs{expected}" in markup

    def test_渲染墨迹比名义值高约百分之四(self):
        """花字/前端预览要对齐的是 ASS 实际渲染值，不是名义值（见 metrics 注释）。"""
        assert RENDERED_INK_RATIO == pytest.approx(1.08268)
        assert rendered_ink_height(84) == pytest.approx(84 * RENDERED_INK_RATIO)


def make_timeline(lines: list[dict], style_source, enabled: bool = True):
    """最小时间轴：`subtitle_lines_of` 只读 subtitles，不碰整份 Timeline。"""
    subtitles = {
        "enabled": enabled,
        "lines": lines,
        "style": SubtitleStyleSpec().to_dict(),
    }
    if style_source is not None:
        subtitles["style_source"] = style_source
    return SimpleNamespace(
        subtitles=subtitles,
        canvas={"w": CANVAS[0], "h": CANVAS[1]},
        fps=FPS,
    )


def parsed(timeline, style=None) -> list:
    return subtitle_lines_of(timeline, style or SubtitleStyleSpec().to_style(CANVAS),
                             CANVAS, [])


MEASURED = {"kind": "measured", "sample": "样本"}
MANUAL = {"kind": "manual"}


class TestOverrideRuleSharedByPreviewAndExport:
    """有/无 override × manual/measured 的组合，预览与出片必须同一结果。"""

    def test_量测工程_量测override生效并归中(self):
        # position_x 0.52 离中心 6% 内：和出片一样归中，避免整排字幕往右歪
        lines = [{"id": "s1", "start_frame": 0, "end_frame": 30, "text": "国",
                  "color": "#FF0011",
                  "style_override": {"size_pct": 5.0, "position_x": 0.52}}]
        line, = parsed(make_timeline(lines, MEASURED))

        assert line.color == "#FF0011"
        assert line.manual_style is False
        assert line.style is not None
        assert line.style.size == pytest.approx(5.0 / 100 * 1920)
        assert line.style.x == pytest.approx(0.5 * 1080)

    def test_手调工程_量测override整份让位(self):
        """用户拖过整片样式后，旧量测的逐行 override 不能再盖回去。"""
        lines = [{"id": "s1", "start_frame": 0, "end_frame": 30, "text": "国",
                  "style_override": {"size_pct": 5.0, "color": "#FF0011"}}]
        line, = parsed(make_timeline(lines, MANUAL))

        assert line.style is None
        assert line.manual_style is False
        assert line.color is None

    def test_手调工程_手调override保留(self):
        lines = [{"id": "s1", "start_frame": 0, "end_frame": 30, "text": "国",
                  "style_override": {"_manual": True, "size_pct": 6.0}}]
        line, = parsed(make_timeline(lines, MANUAL))

        assert line.manual_style is True
        assert line.style is not None
        assert line.style.size == pytest.approx(6.0 / 100 * 1920)

    def test_老工程没有style_source_override照用(self):
        lines = [{"id": "s1", "start_frame": 0, "end_frame": 30, "text": "国",
                  "style_override": {"size_pct": 3.0}}]
        line, = parsed(make_timeline(lines, None))

        assert line.style is not None
        assert line.style.size == pytest.approx(3.0 / 100 * 1920)

    def test_量测工程超宽行自动缩字_预览同一份(self):
        """防出框缩字只在非 manual 工程生效；预览走同一个函数，不能各缩各的。"""
        from server.api.preview_subtitles import _lines_of

        text = "这是一行特别特别长的字幕" * 4
        lines = [{"id": "s1", "start_frame": 0, "end_frame": 30, "text": text}]
        small = (540, 960)
        timeline = make_timeline(lines, MEASURED)
        timeline.canvas = {"w": small[0], "h": small[1]}
        style = SubtitleStyleSpec().to_style(small)
        warnings: list = []

        export_lines = subtitle_lines_of(timeline, style, small, warnings)
        preview_context = (timeline, style, small, None, None, None, FPS)
        preview_lines = _lines_of(preview_context, warnings, effects_usable=False)

        assert export_lines[0].style.size < style.size  # 真的缩了
        assert preview_lines[0].style.size == export_lines[0].style.size

    def test_手调工程超宽行不缩字(self):
        from server.api.preview_subtitles import _lines_of

        text = "这是一行特别特别长的字幕" * 4
        lines = [{"id": "s1", "start_frame": 0, "end_frame": 30, "text": text}]
        small = (540, 960)
        timeline = make_timeline(lines, MANUAL)
        timeline.canvas = {"w": small[0], "h": small[1]}
        style = SubtitleStyleSpec().to_style(small)
        warnings: list = []

        preview_context = (timeline, style, small, None, None, None, FPS)
        preview_lines = _lines_of(preview_context, warnings, effects_usable=False)

        assert preview_lines[0].style is None


# ---------- 真渲染对拍：ASS vs 花字 PNG ----------


def _measure_ink(path: Path, alpha: bool) -> int:
    """量图像里墨迹的像素高度（两套渲染共用同一阈值）。"""
    cv2 = pytest.importorskip("cv2")
    numpy = pytest.importorskip("numpy")
    image = cv2.imdecode(numpy.fromfile(str(path), dtype=numpy.uint8),
                         cv2.IMREAD_UNCHANGED)
    assert image is not None, f"读不出渲染结果：{path}"
    if image.ndim == 3 and image.shape[2] == 4:
        mask = image[:, :, 3]
    elif image.ndim == 3:
        mask = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        mask = image
    rows = numpy.where((mask > INK_THRESHOLD).any(axis=1))[0]
    return 0 if len(rows) == 0 else int(rows[-1] - rows[0] + 1)


def _font_of(label: str):
    return {choice.label: choice for choice in selectable_fonts()}[label]


def render_ass_ink(font: str, canvas: tuple[int, int], size_pct: float,
                   folder: Path) -> int:
    """真跑一遍 libass（ffmpeg subtitles 滤镜），量 ASS 文字的墨迹高。"""
    import shutil
    import subprocess

    from server.infra.media import find_ffmpeg

    choice = _font_of(font)
    source = REPO_ROOT / "assets" / "fonts" / choice.file
    if not source.is_file():
        pytest.skip(f"没有字体文件：{choice.file}")
    # libass 按字体文件里的家族名找字，fontsdir 里放一份就够
    shutil.copyfile(source, folder / f"font{Path(choice.file).suffix}")
    style = SubtitleStyleSpec(font=font, size_pct=size_pct).to_style(canvas)
    document = build([SubtitleLine(start_frame=0, end_frame=30, text=REFERENCE_TEXT)],
                     style, canvas, FPS)
    (folder / "sub.ass").write_text(document.content, encoding="utf-8")
    subprocess.run([
        str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=black:s={canvas[0]}x{canvas[1]}:d=0.1",
        "-frames:v", "1", "-vf", "subtitles=sub.ass:fontsdir=.", "ass.png",
    ], cwd=folder, check=True)
    return _measure_ink(folder / "ass.png", alpha=False)


def render_huazi_ink(font: str, canvas: tuple[int, int], size_pct: float,
                     folder: Path) -> int:
    """真跑一遍花字栅格器，量花字 PNG 的墨迹高。

    用「只有一层纯填充」的花字样式：描边/阴影/发光层不是字号，会把包围盒撑大，
    对拍时只比字形本身。
    """
    from server.domain.render.models import HuaziOverlaySpec
    from server.domain.subtitle.huazi_style import HuaziCatalog, HuaziLayer, HuaziStyle
    from server.infra.render import HuaziOverlayFactory

    style = HuaziStyle(
        id="ink_probe", name="墨迹对拍", kind="sdf", font=font,
        layers=(HuaziLayer(0.0, (0.0, 0.0), "#FFFFFF"),))
    factory = HuaziOverlayFactory(HuaziCatalog(styles=(style,)),
                                  REPO_ROOT / "assets" / "fonts", folder / "cache")
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    spec = HuaziOverlaySpec(
        id="ink_probe", style_id="ink_probe", text=REFERENCE_TEXT, start_frame=0,
        end_frame=30, ink_height=size_pct / 100 * canvas[1],
        x=canvas[0] // 2, y=canvas[1] // 2,
        canvas_w=canvas[0], canvas_h=canvas[1], font=font)
    path = factory(spec)
    assert path is not None, "花字图没栅格出来"
    return _measure_ink(path, alpha=True)


@pytest.mark.render
class TestAssVsHuaziInkHeight:
    """同一行、同字号：ASS 与花字 PNG 的可见墨迹高差 ≤3%。"""

    @pytest.mark.parametrize("font", ["特黑体", "思源黑体", "OPPO Sans M", "OPPO Sans H"])
    def test_成片画布_两套渲染墨迹高一致(self, font, tmp_path):
        canvas = (1080, 1920)
        ass_ink = render_ass_ink(font, canvas, DEFAULT_SIZE_PCT, tmp_path)
        huazi_ink = render_huazi_ink(font, canvas, DEFAULT_SIZE_PCT, tmp_path)

        expected = rendered_ink_height(DEFAULT_SIZE_PCT / 100 * canvas[1])
        assert ass_ink > 0 and huazi_ink > 0
        assert abs(ass_ink - huazi_ink) / huazi_ink <= 0.03, (
            f"{font}：ASS {ass_ink}px vs 花字 {huazi_ink}px，差超过 3%")
        # 两边都不能只是"彼此一样"，还要贴着名义墨迹高（× 渲染差）
        assert abs(ass_ink - expected) / expected <= 0.03
        assert abs(huazi_ink - expected) / expected <= 0.03

    def test_720p画布也一致(self, tmp_path):
        """换画布同一个比例换算，别只在 1080p 上碰巧对上。"""
        canvas = (720, 1280)
        ass_ink = render_ass_ink("特黑体", canvas, DEFAULT_SIZE_PCT, tmp_path)
        huazi_ink = render_huazi_ink("特黑体", canvas, DEFAULT_SIZE_PCT, tmp_path)

        expected = rendered_ink_height(DEFAULT_SIZE_PCT / 100 * canvas[1])
        assert abs(ass_ink - huazi_ink) / huazi_ink <= 0.03
        assert abs(ass_ink - expected) / expected <= 0.03


# ---------- 预览接口：逐行 override 不再被前端提前删掉 ----------


class TestPreviewApiAppliesOverride:
    """前端 2.6 起把草稿行原样发过来；后端必须按 style_source 的规则处理 override。"""

    @pytest.fixture()
    def client(self, tmp_path):
        from fastapi.testclient import TestClient

        from server.api import create_app
        from server.infra.config import AppConfig

        config = AppConfig(
            projects_dir=tmp_path / "projects",
            library_dir=tmp_path / "library",
            output_dir=tmp_path / "output",
            text_animations_file=REPO_ROOT / "config" / "text_animations.json",
            huazi_styles_file=REPO_ROOT / "config" / "huazi_styles.json",
            texture_root=tmp_path / "textures",
        )
        return TestClient(create_app(config))

    @staticmethod
    def body(style_source, override) -> dict:
        return {
            "subtitles": {
                "enabled": True,
                "style": SubtitleStyleSpec().to_dict(),
                "style_source": style_source,
                "lines": [{
                    "id": "s1", "start_frame": 0, "end_frame": 30, "text": "国",
                    "style_override": override,
                }],
            },
            "canvas": {"w": 1080, "h": 1920},
            "fps": "30",
        }

    @staticmethod
    def font_size_of(ass: str) -> int:
        """ASS 里的字号：有行内 \\fs 用它，没有就是 Style 的字号。"""
        import re
        match = re.search(r"\\fs(\d+)", ass)
        if match:
            return int(match.group(1))
        style_line = next(row for row in ass.splitlines() if row.startswith("Style: "))
        return int(style_line.split(",")[2])

    def test_量测工程的逐行字号和颜色进ASS(self, client):
        from server.domain.subtitle.style import rgb_to_ass

        response = client.post("/api/subtitles/preview.ass",
                               json=self.body(MEASURED, {"size_pct": 5.0, "color": "#FF0011"}))
        ass = response.json()["ass"]

        assert response.status_code == 200
        assert self.font_size_of(ass) == round(5.0 / 100 * 1920 / TEHEI_INK_RATIO)
        assert f"\\c{rgb_to_ass('#FF0011')}" in ass
        assert "\\pos(540," in ass  # 量测位置离中心近，按出片规则归中

    def test_手调工程不再认旧的量测override(self, client):
        response = client.post("/api/subtitles/preview.ass",
                               json=self.body(MANUAL, {"size_pct": 5.0, "color": "#FF0011"}))
        ass = response.json()["ass"]

        assert response.status_code == 200
        assert self.font_size_of(ass) == 141  # 工程样式字号，不是 161
        assert "\\c&H001100FF" not in ass

    def test_手调工程保留手调override(self, client):
        response = client.post("/api/subtitles/preview.ass",
                               json=self.body(MANUAL, {"_manual": True, "size_pct": 5.0}))
        ass = response.json()["ass"]

        assert response.status_code == 200
        assert self.font_size_of(ass) == round(5.0 / 100 * 1920 / TEHEI_INK_RATIO)
