"""P1：字幕行的 origin/source 字段、重建复用旧 id、区间外行不被吞。

只读纯函数 + 模型 + 校验；不跑模型/不渲染。
"""

from types import SimpleNamespace

from server.domain.subtitle.provenance import (
    ORIGIN_GENERATED,
    ORIGIN_IMPORTED,
    ORIGIN_MANUAL,
    ORIGIN_UNKNOWN,
    ORIGINS,
    anchor_of,
    carry_over_lines,
    normalize_origin,
    outside_lines,
    stamp,
)
from server.domain.timeline import Timeline
from server.domain.timeline.models import SubtitleLine
from server.domain.timeline.validator import TimelineValidator
from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import subtitle_lines


def _timeline(lines: list[dict], brolls=None) -> Timeline:
    return Timeline.from_dict({
        "project_id": "prj_test", "fps": "30", "duration_frames": 600,
        "canvas": {"w": 720, "h": 1280}, "base": {"asset_id": "a"},
        "brolls": brolls or [{"id": "br_1", "start_frame": 30, "end_frame": 90,
                              "asset": {"asset_id": "m1"}}],
        "subtitles": {"enabled": True, "lines": lines},
    })


def _line(line_id: str, start: int, end: int, text: str, **extra) -> dict:
    return {"id": line_id, "start_frame": start, "end_frame": end, "text": text, **extra}


def _script(*rows) -> VideoScript:
    return VideoScript(asset_id="sample_v01", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


class TestOriginField:
    def test_认识五个来源_其它当_unknown(self):
        assert set(ORIGINS) == {"manual", "generated", "imported",
                                "digital_human", "unknown"}
        assert normalize_origin("generated") == ORIGIN_GENERATED
        assert normalize_origin("manual") == ORIGIN_MANUAL
        assert normalize_origin("imported") == ORIGIN_IMPORTED
        assert normalize_origin("瞎写") == ORIGIN_UNKNOWN
        assert normalize_origin(None) == ORIGIN_UNKNOWN

    def test_生成行带_origin_generated_和_source(self):
        source = {"kind": "script", "asset_id": "sample_v01", "script_version": "9|x|320"}

        lines = subtitle_lines(_script((30, 45, "第一句")), [(30, 90)], fps=30,
                               origin=ORIGIN_GENERATED, source=source)

        assert lines[0]["origin"] == ORIGIN_GENERATED
        assert lines[0]["source"] == source

    def test_stamp_不改原对象(self):
        rows = [_line("a", 0, 10, "x")]

        stamped = stamp(rows, ORIGIN_IMPORTED)

        assert rows[0] == _line("a", 0, 10, "x")
        assert stamped[0]["origin"] == ORIGIN_IMPORTED

    def test_模型_round_trip_带来源(self):
        data = {"id": "se_1", "start_frame": 0, "end_frame": 30, "text": "一",
                "origin": "manual", "source": {"kind": "script", "asset_id": "a"}}

        assert SubtitleLine.from_dict(data).to_dict() == {
            **data, "char_times": [], "highlight": [], "style_override": None,
            "pos_override": None, "locked": False}

    def test_旧行没有来源字段也能读(self):
        line = SubtitleLine.from_dict({"id": "se_1", "start_frame": 0,
                                       "end_frame": 30, "text": "旧"})

        assert line.origin is None and line.source is None


class TestDigitalHumanOrigin:
    def test_数字人整轨字幕标_digital_human(self):
        from server.domain.digital_human.transcript import subtitles_of

        lines = subtitles_of("第一句话。第二句话。", 300, 30)

        assert lines
        assert {row["origin"] for row in lines} == {"digital_human"}


class TestValidatorOrigin:
    def _issues(self, lines):
        return TimelineValidator().validate(_timeline(lines)).issues

    def test_合法来源不报(self):
        for origin in ORIGINS:
            assert self._issues([_line("a", 0, 30, "x", origin=origin)]) == []

    def test_来源写错报人话(self):
        issues = self._issues([_line("a", 0, 30, "x", origin="bot")])

        assert [item.code for item in issues] == ["SUB_BAD_ORIGIN"]
        assert "来源标记看不懂" in issues[0].message
        assert "bot" in issues[0].message

    def test_source_格式不对报错_旧字符串来源兼容(self):
        bad = self._issues([_line("a", 0, 30, "x", source=123)])
        assert [item.code for item in bad] == ["SUB_BAD_SOURCE"]
        # SRT 导入的历史数据 source 是字符串 "imported"，不能报错
        assert self._issues([_line("a", 0, 30, "x", source="imported")]) == []


class TestCarryOverIds:
    def test_同文同时间_复用旧_id_并带过动画花字(self):
        old = [_line("sub_manual_1", 30, 45, "第一句",
                     animation={"preset": "fade_in"}, huazi={"style": "gold"})]
        generated = [_line("se_1", 30, 45, "第一句")]

        result = carry_over_lines(generated, old)

        assert result[0]["id"] == "sub_manual_1"
        assert result[0]["animation"] == {"preset": "fade_in"}
        assert result[0]["huazi"] == {"style": "gold"}

    def test_文字或时间对不上_不瞎复用(self):
        old = [_line("se_9", 30, 45, "旧文字")]
        generated = [_line("se_1", 30, 45, "新文字"), _line("se_2", 46, 60, "旧文字")]

        result = carry_over_lines(generated, old)

        assert [row["id"] for row in result] == ["se_1", "se_2"]

    def test_旧_id_已被占用不覆盖(self):
        old = [_line("se_1", 30, 45, "第一句")]
        generated = [_line("se_1", 0, 10, "别的行"), _line("se_2", 30, 45, "第一句")]

        result = carry_over_lines(generated, old)

        assert [row["id"] for row in result] == ["se_1", "se_2"]

    def test_锚点是去空格文字加起点(self):
        assert anchor_of(_line("a", 30, 45, " 第一句 ")) == ("第一句", 30)


class TestOutsideLines:
    def test_区间外旧行补回来_区间内的不重复(self):
        lines = [_line("se_1", 30, 45, "新生成的")]
        old = [_line("sub_manual_1", 30, 45, "旧区间内"),
               _line("sub_manual_9", 200, 220, "区间外手建")]

        result = outside_lines(lines, old, [(30, 90)])

        assert [row["id"] for row in result] == ["se_1", "sub_manual_9"]

    def test_首尾相接不算在区间内(self):
        lines: list[dict] = []
        old = [_line("se_x", 90, 100, "紧贴区间尾")]

        assert outside_lines(lines, old, [(30, 90)]) == old
