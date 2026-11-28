"""预览 ASS 和出片 ASS 的结构一致性。

预览（`POST /api/subtitles/preview.ass`，给前端 JASSUB 用）和出片
（`plan_from_timeline` → `subtitle.ass`）应该是同一份 ASS。只要两边有一步算得不一样，
用户看到的就是「预览好好的，导出后字幕位置/字号/字体变了」——而且不报错、不留日志。

T-08.2 的验收口径：起止帧 ±1、位置 ≤2px、字号 ≤2%、颜色完全一致、逐行字体正确
（docs/UPGRADE_BACKLOG_2026-11.md）。容差的来历：

  · 起止帧 ±1：ASS 时间单位是厘秒，30fps 一帧 = 3.33cs，帧号换算要四舍五入到厘秒；
  · 位置 ≤2px：`\\pos` 是整数像素，样式从 1920 基准缩到画布时有一次 round；
    2px 是 libass 定位本身实测的偏差量级（style.py 的 position_tag 注释、
    docs/ENV_VERIFIED.md 第 254 行），小于它屏幕上分不出来，再大就说明两边
    不是同一套换算了；
  · 字号 ≤2%：Fontsize 是取整后的整数，2% 能吸收一次取整，但挡得住「差一档」；
  · 颜色必须逐字节相等：ASS 是 &HAABBGGRR，红蓝写反不报错，只能靠全等抓。

纯文本解析，不渲染、不标 render。
"""

import re
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from golden.timeline_fixture import FakeProbe, make_resolver
from server.api import create_app
from server.domain.render.plan_from_timeline import plan_from_timeline
from server.domain.subtitle.ass_writer import STYLE_FORMAT
from server.domain.timeline import Timeline
from server.infra.config import AppConfig

FPS = Fraction(30, 1)
CANVAS = (720, 1280)

#: 1 帧 = 100/30 ≈ 3.33 厘秒。ASS 只能存到厘秒，所以时间差按它算。
FRAME_CS = 100 / float(FPS)
#: 位置/边距容差（像素）。来由见模块 docstring。
POSITION_PX = 2
#: 字号相对容差。来由见模块 docstring。
FONT_SIZE_RATIO = 0.02

#: 逐行要覆盖的字体：用户看到的名字 → libass 认的内部家族名。
#: OPPO 五个字体文件里的 OS/2 字重全写着 400，只能靠家族名区分，
#: 所以每一档都必须在 ASS 里写成自己的内部名（见 domain/subtitle/fonts.py）。
FONT_INTERNALS = (
    ("特黑体", "Source Han Sans CN Heavy"),
    ("思源黑体", "Source Han Sans CN Bold"),
    ("OPPO Sans B", "OPPOSans B"),
    ("OPPO Sans H", "OPPOSans H"),
)

POS_PATTERN = re.compile(r"\\pos\((-?\d+),(-?\d+)\)")
FS_PATTERN = re.compile(r"\\fs(\d+(?:\.\d+)?)")
FN_PATTERN = re.compile(r"\\fn([^\\{}]+)")
FILL_PATTERN = re.compile(r"\\c&H([0-9A-Fa-f]{8})&?")
OUTLINE_PATTERN = re.compile(r"\\3c&H([0-9A-Fa-f]{8})&?")
TAG_BLOCK_PATTERN = re.compile(r"\{([^{}]*)\}")


def _subtitles() -> dict:
    """一份带工程样式 + 逐行字体覆盖的草稿。

    每行换一个字体，是为了让逐行 `\\fn` 真的进 ASS —— 只改整份 Style 的话，
    测不到逐行覆盖那条路（那正是「面板改了预览不变」的高发区）。
    """
    lines = []
    for index, (label, _internal) in enumerate(FONT_INTERNALS):
        lines.append({
            "id": f"s{index + 1}",
            "start_frame": index * 30,
            "end_frame": (index + 1) * 30,
            "text": f"第{index + 1}行",
            "style_override": {"font": label},
        })
    # 第 2 行再叠字号/位置/颜色覆盖：这几项以前只改面板，预览和出片都不动（审计 P1-2）
    lines[1]["style_override"].update(
        {"size_pct": 5.0, "position_x": 0.5, "position_y": 0.7, "color": "#FF0000"})
    return {
        "enabled": True,
        # 描边用蓝色（#0000FF）：ASS 是 BGR，写反会变成 &H000000FF（红），一断言就露。
        "style": {"font": "思源黑体", "size_pct": 4.375, "color": "#FFFFFF",
                  "outline_color": "#0000FF", "outline_pct": 0.4297,
                  "position_x": 0.5083, "position_y": 0.7039},
        "lines": lines,
    }


def _project(subtitles: dict) -> dict:
    return {
        "schema_version": "2.0", "project_id": "prj_parity", "fps": str(FPS),
        "duration_frames": 120,
        "canvas": {"w": CANVAS[0], "h": CANVAS[1], "bg": "#101010"},
        "base": {"asset_id": "ast_base", "in_frame": 0, "out_frame": 120},
        "brolls": [], "subtitles": subtitles, "audio_tracks": [],
    }


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """真应用（预览接口要它的样式模板/预设表）；不渲染，所以显式给软件编码器跳过探测。"""
    root = tmp_path_factory.mktemp("preview_export")
    config = AppConfig(projects_dir=root / "projects", library_dir=root / "library",
                       output_dir=root / "output")
    return create_app(config, encoder="libx264")


@pytest.fixture(scope="module")
def layouts(app, tmp_path_factory) -> dict:
    """同一份时间轴走两条路：预览接口拿 ASS 文本，出片转换器写 ASS 文件。

    出片这边直接调 `plan_from_timeline` —— `render_project` 内部走的就是它；
    fonts 只决定 fontsdir（字体拷进工作目录），不进 ASS 内容，所以不用给。
    """
    subtitles = _subtitles()
    response = TestClient(app).post(
        "/api/subtitles/preview.ass",
        json={"subtitles": subtitles, "canvas": {"w": CANVAS[0], "h": CANVAS[1]},
              "fps": str(FPS)})
    assert response.status_code == 200, response.text

    workdir = tmp_path_factory.mktemp("export")
    plan_from_timeline(Timeline.from_dict(_project(subtitles)), make_resolver(),
                       FakeProbe(), workdir, announce=False,
                       style_template=app.state.style_template,
                       animation_catalog=app.state.animation_catalog,
                       huazi_catalog=app.state.huazi_catalog)
    return {
        "preview": response.json()["ass"],
        "export": (workdir / "subtitle.ass").read_text(encoding="utf-8"),
    }


def _style_fields() -> list[str]:
    """Style 行的字段名，直接从 ass_writer.STYLE_FORMAT 取，避免手抄一份。"""
    return STYLE_FORMAT.removeprefix("Format:").strip().split(",")


def _style_of(ass: str) -> dict:
    row = next(line for line in ass.splitlines() if line.startswith("Style:"))
    values = row.removeprefix("Style:").strip().split(",")
    return dict(zip(_style_fields(), values))


def _time_to_cs(text: str) -> int:
    """ASS 时间 "H:MM:SS.cc" → 厘秒。cc 是百分之一秒，不是帧。"""
    hours, minutes, rest = text.strip().split(":")
    seconds, centis = rest.split(".")
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 100 + int(centis)


def _parse_dialogues(ass: str) -> list[dict]:
    """Dialogue 行 → 结构字段。Text 里可能有逗号，所以只切前 9 个。"""
    rows = []
    for line in ass.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        fields = line.removeprefix("Dialogue:").strip().split(",", 9)
        rows.append({
            "start_cs": _time_to_cs(fields[1]),
            "end_cs": _time_to_cs(fields[2]),
            "margins": tuple(int(value) for value in fields[5:8]),
            "text": fields[9],
            "tags": "".join(TAG_BLOCK_PATTERN.findall(fields[9])),
        })
    return rows


def _pos_of(tags: str) -> tuple[int, int]:
    match = POS_PATTERN.search(tags)
    assert match, f"这一行没有 \\pos 定位标签：{tags}"
    return int(match.group(1)), int(match.group(2))


def _font_size_of(tags: str, style: str) -> float:
    match = FS_PATTERN.search(tags)
    if match:
        return float(match.group(1))
    # 逐行字体覆盖在预览里退回主字体，build 会省掉重复的 \fs；按 Style 字号算
    return float(_style_of(style)["Fontsize"])


def _font_of(tags: str, style: str) -> str:
    match = FN_PATTERN.search(tags)
    if match:
        return match.group(1).strip()
    return _style_of(style)["Fontname"]


def _line_color_of(tags: str) -> tuple[str, str]:
    fill = FILL_PATTERN.search(tags)
    outline = OUTLINE_PATTERN.search(tags)
    assert fill and outline, f"这一行缺颜色标签：{tags}"
    return fill.group(1), outline.group(1)


def _pairs(layouts: dict) -> list[tuple[dict, dict]]:
    """预览/出片两边按顺序配对。两边都按 start_frame 排过序，配得上。"""
    preview = _parse_dialogues(layouts["preview"])
    export = _parse_dialogues(layouts["export"])
    assert len(preview) == len(export) == len(FONT_INTERNALS), (
        f"行数对不上：预览 {len(preview)} 行，出片 {len(export)} 行，"
        f"时间轴 {len(FONT_INTERNALS)} 行")
    return list(zip(preview, export))


class TestDialogueParity:
    """逐行对比字幕事件本身：时间、位置、边距、文字。"""

    def test_文字一致(self, layouts):
        for preview, export in _pairs(layouts):
            assert TAG_BLOCK_PATTERN.sub("", preview["text"]) == TAG_BLOCK_PATTERN.sub("", export["text"])

    def test_起止时间差不超过1帧(self, layouts):
        for preview, export in _pairs(layouts):
            assert abs(preview["start_cs"] - export["start_cs"]) <= FRAME_CS
            assert abs(preview["end_cs"] - export["end_cs"]) <= FRAME_CS

    def test_位置差不超过2px(self, layouts):
        for preview, export in _pairs(layouts):
            px, py = _pos_of(preview["tags"])
            ex, ey = _pos_of(export["tags"])
            assert abs(px - ex) <= POSITION_PX and abs(py - ey) <= POSITION_PX

    def test_逐行位置覆盖真的落到画面上(self, layouts):
        """第 2 行写了相对坐标 0.5/0.7；两边都按 720×1280 换算成 (360, 896)。"""
        for preview, export in _pairs(layouts):
            if "第2行" not in export["text"]:
                continue
            assert _pos_of(export["tags"]) == (360, 896)
            assert _pos_of(preview["tags"]) == (360, 896)

    def test_边距差不超过2px(self, layouts):
        """Alignment 固定 5、定位全走 \\pos，所以 Margin 只是兜底值；两边必须同口径。"""
        preview_style = _style_of(layouts["preview"])
        export_style = _style_of(layouts["export"])
        for side in ("MarginL", "MarginR", "MarginV"):
            assert abs(int(preview_style[side]) - int(export_style[side])) <= POSITION_PX
        for preview, export in _pairs(layouts):
            for actual, expected in zip(preview["margins"], export["margins"]):
                assert abs(actual - expected) <= POSITION_PX


class TestFontAndSizeParity:
    """字号和逐行字体：预览按同一套内部名找字，出片才和 JASSUB 长得一样。"""

    def test_逐行字体内部名正确(self, layouts):
        export_rows = _parse_dialogues(layouts["export"])
        for row, (label, internal) in zip(export_rows, FONT_INTERNALS):
            assert _font_of(row["tags"], layouts["export"]) == internal, (
                f"「{label}」的 ASS 字体应该是内部名 {internal!r}，"
                f"实际写的是 {_font_of(row['tags'], layouts['export'])!r}")
        # 预览只有主字体文件：只换了字体的行在预览里退回主字体（JASSUB 不会整行消失）；
        # 还带字号/颜色/位置的行保留原字体，预览和出片仍一致。
        main = _style_of(layouts["preview"])["Fontname"]
        preview_fonts = [_font_of(row["tags"], layouts["preview"])
                         for row in _parse_dialogues(layouts["preview"])]
        expected = [main, FONT_INTERNALS[1][1], main, main]
        assert preview_fonts == expected

    def test_字号差不超过百分之二(self, layouts):
        for preview, export in _pairs(layouts):
            preview_font = _font_of(preview["tags"], layouts["preview"])
            export_font = _font_of(export["tags"], layouts["export"])
            # 只换了字体的行在预览里退回主字体，字号按主字体标定；出片仍按原字体标定。
            # 这类行的字号差是已知限制，不比（预览和出片的字体已经不同）。
            if preview_font != export_font:
                continue
            expected = _font_size_of(export["tags"], layouts["export"])
            actual = _font_size_of(preview["tags"], layouts["preview"])
            assert abs(actual - expected) / expected <= FONT_SIZE_RATIO

    def test_全局字号差不超过百分之二(self, layouts):
        preview_size = float(_style_of(layouts["preview"])["Fontsize"])
        export_size = float(_style_of(layouts["export"])["Fontsize"])
        assert abs(preview_size - export_size) / export_size <= FONT_SIZE_RATIO

    def test_颜色逐字节相等(self, layouts):
        """全等，不给容差：ASS 是 &HAABBGGRR，红蓝互换也是「合法的颜色码」。"""
        for preview, export in _pairs(layouts):
            assert _line_color_of(preview["tags"]) == _line_color_of(export["tags"])


class TestStyleLineParity:
    """整份 ASS 的 Style 行：出片和预览必须是同一套字体、颜色、字号。"""

    def test_字体内部名一致(self, layouts):
        preview = _style_of(layouts["preview"])
        export = _style_of(layouts["export"])
        # 工程样式写的是「思源黑体」，ASS 里必须是它对应的内部家族名
        assert export["Fontname"] == "Source Han Sans CN Bold"
        assert preview["Fontname"] == export["Fontname"]

    def test_颜色是_BGR_且两边一致(self, layouts):
        preview = _style_of(layouts["preview"])
        export = _style_of(layouts["export"])
        # 白字、蓝描边。蓝的 RGB 是 0000FF，BGR 写出来是 FF0000；
        # 写成 RGB 的话这里会变成 0000FF，正好抓住红蓝写反。
        assert export["PrimaryColour"] == "&H00FFFFFF"
        assert export["OutlineColour"] == "&H00FF0000"
        assert preview["PrimaryColour"] == export["PrimaryColour"]
        assert preview["OutlineColour"] == export["OutlineColour"]

    def test_逐行红色覆盖是_BGR_写法(self, layouts):
        """第 2 行覆盖成红色 #FF0000；ASS 里应该是 &H000000FF（BGR），不是 &H00FF0000。"""
        rows = _parse_dialogues(layouts["export"])
        fills = [_line_color_of(row["tags"])[0] for row in rows]
        assert fills[1] == "000000FF"
        assert fills[0] == "00FFFFFF"
