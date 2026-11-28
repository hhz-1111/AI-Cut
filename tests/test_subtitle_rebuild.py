"""字幕重建：文案去重、逐行样式进 ASS、防出框。"""

import re

from golden.timeline_fixture import convert, timeline
from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import subtitle_lines


def _font_size(dialogue: str) -> int:
    """行内 `\\fs` 的字号（逐行覆盖现在和字体/描边/阴影写在同一个标签块里）。"""
    return int(re.search(r"\\fs(\d+)", dialogue).group(1))


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id="src", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


def ass_lines(tmp_path) -> list[str]:
    text = (tmp_path / "subtitle.ass").read_text(encoding="utf-8")
    return [row for row in text.splitlines() if row.startswith("Dialogue: 1,")]


def styles_spec(**overrides) -> dict:
    base = {"font": "特黑体", "size_pct": 4.5, "bold": True,
            "color": "#FBDD03", "outline_color": "#000000", "outline_pct": 0.4297,
            "position_x": 0.5, "position_y": 0.72,
            "width_scale": 1.0, "letter_spacing_pct": 0.0}
    base.update(overrides)
    return base


class TestMergeSameText:
    def test_相邻同文合并成一条(self):
        script = script_with(
            (30, 35, "从事普拉提教学"), (35, 40, "从事普拉提教学"),
            (40, 44, "从事普拉提教学"), (44, 60, "体态更加挺拔"))

        lines = subtitle_lines(script, [(30, 60)], fps=30)

        assert [row["text"] for row in lines] == ["从事普拉提教学", "体态更加挺拔"]
        assert lines[0]["start_frame"] == 30
        assert lines[0]["end_frame"] == 44
        assert lines[-1]["end_frame"] == 60

    def test_隔很久的重复不合并(self):
        script = script_with((30, 40, "练起来"), (120, 130, "练起来"))

        lines = subtitle_lines(script, [(30, 130)], fps=30)

        assert [row["text"] for row in lines] == ["练起来", "练起来"]


class TestLineStyleInAss:
    def test_逐行字号颜色位置写进行内标签(self, tmp_path):
        subtitles = {
            "enabled": True,
            "style": styles_spec(),
            "style_source": {"kind": "measured"},
            "lines": [
                {"id": "a", "start_frame": 0, "end_frame": 30, "text": "第一行"},
                {"id": "b", "start_frame": 30, "end_frame": 60, "text": "第二行",
                 "style_override": {"size_pct": 6.7, "color": "#FFFFFF",
                                    "position_x": 0.5, "position_y": 0.66,
                                    "width_scale": 0.73,
                                    "letter_spacing_pct": -0.5}},
            ],
        }
        project = timeline(subtitles=subtitles, brolls=[])

        result = convert(project, tmp_path=tmp_path)

        assert result.warnings == []
        dialogues = ass_lines(tmp_path)
        plain, overridden = dialogues[0], dialogues[1]
        assert "\\fs" not in plain
        assert "\\fs144" in overridden             # 6.7% → 720p Fontsize 144
        assert "\\pos(360,845)\\an5" in overridden  # y=0.66 → 845
        assert "\\fscx73" in overridden             # 逐行横向 73%
        assert "\\fsp-6.4" in overridden            # -0.5% → 720p -6.4px
        assert r"\c&H00FFFFFF" in overridden
        assert r"\c&H0003DDFB" in plain            # #FBDD03（BGR）

    def test_没写覆盖的行仍按主样式(self, tmp_path):
        subtitles = {
            "enabled": True,
            "style": styles_spec(),
            "style_source": {"kind": "measured"},
            "lines": [{"id": "a", "start_frame": 0, "end_frame": 30, "text": "只有一行"}],
        }
        project = timeline(subtitles=subtitles, brolls=[])

        convert(project, tmp_path=tmp_path)

        assert "\\fs" not in ass_lines(tmp_path)[0]


class TestWidthGuard:
    def test_太宽的行缩字号并提醒(self, tmp_path):
        subtitles = {
            "enabled": True,
            "style": styles_spec(size_pct=6.0),
            "style_source": {"kind": "measured"},
            "lines": [{"id": "a", "start_frame": 0, "end_frame": 30,
                       "text": "可以激活深层肌肉"}],
        }
        project = timeline(subtitles=subtitles, brolls=[])

        result = convert(project, tmp_path=tmp_path)

        codes = [warning.code for warning in result.warnings]
        assert "SUBTITLE_TOO_WIDE" in codes
        assert "缩小" in result.warnings[0].message
        dialogue = ass_lines(tmp_path)[0]
        size = _font_size(dialogue)
        assert 100 < size < 193    # 比全局 6% 对应的小

    def test_老工程没有来源标记不缩(self, tmp_path):
        subtitles = {
            "enabled": True,
            "style": styles_spec(size_pct=6.0),
            "lines": [{"id": "a", "start_frame": 0, "end_frame": 30,
                       "text": "可以激活深层肌肉"}],
        }
        project = timeline(subtitles=subtitles, brolls=[])

        result = convert(project, tmp_path=tmp_path)

        assert all(warning.code != "SUBTITLE_TOO_WIDE" for warning in result.warnings)

class TestMergeAfterClipping:
    def test_跨区间边界的同文行合并成一条(self):
        script = script_with((140, 180, "更不会伤关节"))

        lines = subtitle_lines(script, [(100, 160), (160, 220)], fps=30)

        assert [row["text"] for row in lines] == ["更不会伤关节"]
        assert lines[0]["start_frame"] == 140
        assert lines[0]["end_frame"] >= 180   # 跨两段替换区间，一直显示到区间尾

    def test_一帧尾巴被合并没有一闪而过(self):
        script = script_with((150, 161, "我们课程是可以回放"))

        lines = subtitle_lines(script, [(100, 160), (160, 240)], fps=30)

        assert len(lines) == 1
        assert lines[0]["end_frame"] - lines[0]["start_frame"] > 1   # 不再有 1 帧块


class TestWidthGuard90:
    def test_长句按画布九成宽收(self, tmp_path):
        subtitles = {
            "enabled": True,
            "style": styles_spec(size_pct=5.4),
            "style_source": {"kind": "measured"},
            "lines": [{"id": "a", "start_frame": 0, "end_frame": 30,
                       "text": "可以激活深层肌肉"}],
        }
        project = timeline(subtitles=subtitles, brolls=[])

        result = convert(project, tmp_path=tmp_path)

        assert any(warning.code == "SUBTITLE_TOO_WIDE" for warning in result.warnings)
        dialogue = ass_lines(tmp_path)[0]
        size = _font_size(dialogue)
        assert size < 182        # 5.4% → ~185，被缩过
