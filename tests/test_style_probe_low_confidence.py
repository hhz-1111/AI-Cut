"""低置信度样式量测保护：别把量错的颜色/位置写进工程。

真实 BUG（新片 d42b7b3b…，25fps，720×1280）：源片字幕实际是**白色居中**，
但 `style_probe` 把两行纯色样本（紫 #B783B8 / 白 #FEFDFD）当成了「主样式」，
在 `confidence=0.57`、`font_confidence=0.0` 的情况下仍写入了
`color=#B783B8、position_x=0.409`，还落了逐行 override → 用户看到紫色+位置奇怪。

修复口径：
  · `mixed`（纯色行之间颜色/字号不统一）且 `confidence < mixed_min_confidence(0.70)`
    → 整份不写样式、不写逐行 override（可保留可信字体，前提是 `font_confidence` 达标）；
  · `font_confidence < min_font_confidence(0.50)` → 不回填字体；
  · 阈值都在 `ProbeOptions` 里，配置 `style_probe` 段可覆盖。

下面这组 measurement 是从 d42 工程的实际量测缓存（`workspace/cache/style_probe/
20a708fc….json`）里抄出来的，字段原样保留。
"""

import copy

from server.domain.subtitle.style_probe import (
    ProbeOptions,
    ProbeResult,
    probe_style,
)

#: d42 的真实量测结果（原样抄自量测缓存；主样式被两行紫色样本带偏）。
D42_MEASUREMENT = {
    "canvas": [720, 1280],
    "width_scale": 1.0665701808253134,
    "letter_spacing_pct": 0.0,
    "outline_pct": 0.0,
    "confidence": 0.57,
    "main": {
        "color": "#B783B8",
        "outline_color": "#855B89",
        "size_pct": 4.0979,
        "position_x": 0.409,
        "position_y": 0.7641,
    },
    "samples": [
        {"text": "什么时候想练了", "start_frame": 83, "end_frame": 116,
         "color": "#B884B9", "outline_color": "#845C88", "size_pct": 4.0865,
         "position_x": 0.409, "position_y": 0.7645, "width_scale": 1.3786,
         "letter_spacing_pct": 0.0, "confidence": 0.768, "pure": False},
        {"text": "拿起手机就可以跟练", "start_frame": 116, "end_frame": 162,
         "color": "#B783B8", "outline_color": "#855B89", "size_pct": 4.0979,
         "position_x": 0.409, "position_y": 0.7641, "width_scale": 1.0697,
         "letter_spacing_pct": 0.0, "confidence": 0.77, "pure": True},
        {"text": "动作非常简单柔和", "start_frame": 162, "end_frame": 198,
         "color": "#FCFAFE", "outline_color": "#A985B9", "size_pct": 9.1541,
         "position_x": 0.1174, "position_y": 0.8266, "width_scale": 0.5,
         "letter_spacing_pct": 0.0, "confidence": 0.783, "pure": False},
        {"text": "没有基础啊", "start_frame": 245, "end_frame": 297,
         "color": "#FCFAFE", "outline_color": "#B59BCA", "size_pct": 9.4884,
         "position_x": 0.2306, "position_y": 0.8301, "width_scale": 0.5008,
         "letter_spacing_pct": 0.0, "confidence": 0.972, "pure": False},
        {"text": "都可以学会", "start_frame": 297, "end_frame": 322,
         "color": "#FCFAFD", "outline_color": "#B699D6", "size_pct": 9.5692,
         "position_x": 0.2542, "position_y": 0.8297, "width_scale": 0.5466,
         "letter_spacing_pct": 0.0, "confidence": 1.0, "pure": False},
        {"text": "课程呢", "start_frame": 322, "end_frame": 338,
         "color": "#FEFDFD", "outline_color": "#030101", "size_pct": 4.734,
         "position_x": 0.5, "position_y": 0.6691, "width_scale": 1.0449,
         "letter_spacing_pct": 0.0, "confidence": 0.773, "pure": True},
        {"text": "还可以回放学习", "start_frame": 338, "end_frame": 374,
         "color": "#FADD05", "outline_color": "#070001", "size_pct": 4.3402,
         "position_x": 0.6507, "position_y": 0.6691, "width_scale": 0.6483,
         "letter_spacing_pct": 0.0, "confidence": 0.87, "pure": False},
        {"text": "每天20分钟", "start_frame": 478, "end_frame": 543,
         "color": "#F1EAE6", "outline_color": "#030000", "size_pct": 6.12,
         "position_x": 0.6014, "position_y": 0.6504, "width_scale": 1.2872,
         "letter_spacing_pct": 0.0, "confidence": 0.704, "pure": False},
    ],
    "skipped": [
        {"text": "什么时候想练了", "reason": "这一行像动画中间帧，没敢用"},
        {"text": "动作非常简单柔和", "reason": "这一行像动画中间帧，没敢用"},
        {"text": "没有基础啊", "reason": "像花字或多色字，没对齐"},
        {"text": "都可以学会", "reason": "像花字或多色字，没对齐"},
        {"text": "还可以回放学习", "reason": "这一行像动画中间帧，没敢用"},
        {"text": "每天20分钟", "reason": "像花字或多色字，没对齐"},
    ],
    "font": "特黑体",
    "font_internal": "Source Han Sans CN Heavy",
    "font_confidence": 0.0,
    "font_scores": {},
}


def d42_lines() -> list[dict]:
    return [{"id": f"se_{index}", "start_frame": sample["start_frame"],
             "end_frame": sample["end_frame"], "text": sample["text"]}
            for index, sample in enumerate(D42_MEASUREMENT["samples"], start=1)]


def with_confidence(measurement: dict, confidence: float) -> dict:
    changed = copy.deepcopy(measurement)
    changed["confidence"] = confidence
    return changed


class TestD42LowConfidence:
    def test_低置信度加颜色字号不统一_整份不写样式(self):
        got = probe_style(D42_MEASUREMENT, d42_lines())

        assert got.style is None
        assert got.line_styles == {}
        assert got.source is None
        assert "置信度 0.57" in got.warnings[0]
        assert "不统一" in got.warnings[0]

    def test_低置信度也不写逐行override_杜绝紫色行残留(self):
        """紫色 #B783B8 / 偏左 0.409 是量错的结果，一个字段都不许漏进工程。"""
        got = probe_style(D42_MEASUREMENT, d42_lines())

        assert got.style is None
        assert not got.line_styles
        assert "#B783B8" not in str(got)

    def test_字体置信度0也不回填字体(self):
        got = probe_style(D42_MEASUREMENT, d42_lines())

        assert got.font is None
        assert got.font_confidence == 0.0

    def test_高置信度仍然正常写样式(self):
        """0.9 这组虽然颜色不统一，但置信度够高（原片就是多色字幕），照旧写。"""
        got = probe_style(with_confidence(D42_MEASUREMENT, 0.9), d42_lines())

        assert got.style is not None
        assert got.style["color"] == "#B783B8"  # 主样式按停留时长选，这是既有口径
        assert got.style["position_x"] == 0.409
        assert set(got.line_styles) == {"se_2", "se_6"}
        assert got.source["confidence"] == 0.9
        assert got.source["mixed"] is True

    def test_字体可信但样式低置信度_只回填字体(self):
        measurement = copy.deepcopy(D42_MEASUREMENT)
        measurement["font_confidence"] = 0.9
        got = probe_style(measurement, d42_lines())

        assert got.style is None
        assert got.line_styles == {}
        assert got.font == "特黑体"
        assert got.font_confidence == 0.9


class TestMixedDetection:
    def test_颜色统一_字号统一但置信度低_不按mixed拦(self):
        """置信度 0.6 高于 min_confidence(0.55)，又没 mixed：只靠低置信度这一条不拦。"""
        measurement = {
            "confidence": 0.6,
            "main": {"color": "#FFFFFF", "position_x": 0.5},
            "samples": [
                {"text": "第一句", "start_frame": 0, "end_frame": 15,
                 "color": "#FFFFFF", "size_pct": 4.5, "position_x": 0.5,
                 "position_y": 0.72, "width_scale": 1.0,
                 "letter_spacing_pct": 0.0, "pure": True},
                {"text": "第二句", "start_frame": 15, "end_frame": 30,
                 "color": "#FEFEFE", "size_pct": 4.51, "position_x": 0.5,
                 "position_y": 0.72, "width_scale": 1.0,
                 "letter_spacing_pct": 0.0, "pure": True},
            ],
        }
        got = probe_style(measurement, [
            {"id": "se_1", "start_frame": 0, "end_frame": 15, "text": "第一句"},
            {"id": "se_2", "start_frame": 15, "end_frame": 30, "text": "第二句"},
        ])

        assert got.style is not None
        assert got.source["mixed"] is False

    def test_只有字号不统一也算mixed(self):
        measurement = copy.deepcopy(D42_MEASUREMENT)
        for sample in measurement["samples"]:
            sample["color"] = "#FFFFFF"  # 颜色统一，只剩字号差（4.1 vs 4.7）
        measurement["confidence"] = 0.6
        got = probe_style(measurement, d42_lines())

        assert got.style is None
        assert "不统一" in got.warnings[0]

    def test_阈值可以配置覆盖(self):
        options = ProbeOptions(mixed_min_confidence=0.5)
        got = probe_style(D42_MEASUREMENT, d42_lines(), options=options)

        assert got.style is not None
        assert got.line_styles

    def test_配置字典也能覆盖新阈值(self):
        options = ProbeOptions.from_dict({"mixed_min_confidence": 0.4})
        got = probe_style(D42_MEASUREMENT, d42_lines(), options=options)

        assert options.mixed_min_confidence == 0.4
        assert got.style is not None

    def test_字体阈值默认0_5_可配置(self):
        measurement = copy.deepcopy(D42_MEASUREMENT)
        measurement["font_confidence"] = 0.4
        assert probe_style(measurement, d42_lines()).font is None

        options = ProbeOptions(min_font_confidence=0.3)
        got = probe_style(measurement, d42_lines(), options=options)
        assert got.font == "特黑体"


# ---------- apply_subtitles：低置信度结果不许落逐行 override ----------


def subtitle_subtitles() -> dict:
    return {
        "enabled": True,
        "style": {"font": "特黑体", "size_pct": 4.5, "color": "#FFFFFF",
                  "position_x": 0.5, "position_y": 0.72},
        "style_source": {"kind": "manual"},
        "lines": [{"id": "se_2", "start_frame": 116, "end_frame": 162,
                   "text": "拿起手机就可以跟练"}],
    }


def run_with_probe(monkeypatch, result: ProbeResult) -> tuple[list[dict], dict, list[str]]:
    from server.api import apply_subtitles

    monkeypatch.setattr(apply_subtitles, "_probe", lambda *args, **kwargs: result)
    lines = subtitle_subtitles()["lines"]
    subtitles = subtitle_subtitles()
    styled, messages = apply_subtitles._with_measured_style(
        None, None, None, [], lines, subtitles, False)
    return styled, subtitles, messages


class TestApplySubtitlesLowConfidence:
    def test_低置信度结果不写逐行override(self, monkeypatch):
        """即使上游误给了 line_styles（契约外），没有 style 就不许落到行上。"""
        styled, subtitles, _messages = run_with_probe(
            monkeypatch,
            ProbeResult(style=None, line_styles={"se_2": {"color": "#B783B8"}}))

        assert styled == subtitle_subtitles()["lines"]
        assert styled[0].get("style_override") is None
        assert subtitles["style"]["color"] == "#FFFFFF"
        assert subtitles["style_source"] == {"kind": "manual"}

    def test_只回填可信字体_不改已有样式来源(self, monkeypatch):
        _styled, subtitles, messages = run_with_probe(
            monkeypatch,
            ProbeResult(style=None, font="思源黑体", font_confidence=0.9))

        assert subtitles["style"]["font"] == "思源黑体"
        assert subtitles["style"]["color"] == "#FFFFFF"      # 其余字段不动
        assert subtitles["style_source"] == {"kind": "manual"}  # 手调来源不被改成 measured
        assert any("字体" in message for message in messages)

    def test_没量到任何东西时原样保留(self, monkeypatch):
        _styled, subtitles, _messages = run_with_probe(monkeypatch, ProbeResult())

        assert subtitles == subtitle_subtitles()

    def test_高置信度仍会写样式和逐行override(self, monkeypatch):
        """不能为了防低置信度把正常量测也拦掉。"""
        result = ProbeResult(
            style={"font": "特黑体", "size_pct": 4.5, "color": "#FFD400",
                   "outline_color": "#000000", "position_x": 0.5,
                   "position_y": 0.72, "box_enabled": False},
            line_styles={"se_2": {"color": "#FFD400"}},
            source={"kind": "measured", "confidence": 0.9, "mixed": True})
        styled, subtitles, _messages = run_with_probe(monkeypatch, result)

        assert styled[0]["style_override"] == {"color": "#FFD400"}
        assert subtitles["style"]["color"] == "#FFD400"
        assert subtitles["style_source"]["kind"] == "measured"
