"""字幕跟着空镜走（follow）：平移、拉长、缩短、拆分、合并、删除都不丢字。

用户 2026-11-22 拍板的新模式：字幕只属于被空镜盖住的段，空镜动了字幕跟着动。
老 retime 是"夹进区间、夹短就删残句"；follow 明确不删夹短的行（文字优先），
没文案时也只映射现有行、不给新区间补空行。
"""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from server.api import apply_subtitles
from server.api.schemas_intervals import SaveBrollIntervalsRequest
from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_follow import follow_lines
from server.domain.video.subtitle_plan import MODE_FIXED, MODE_FOLLOW


def _line(start: int, end: int, text: str, **extra) -> dict:
    return {"id": f"se_{start}", "start_frame": start, "end_frame": end,
            "text": text, **extra}


def _script(*rows) -> VideoScript:
    return VideoScript(asset_id="sample", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


def _spans(rows) -> list[tuple[int, int]]:
    return [(row["start_frame"], row["end_frame"]) for row in rows]


def _texts(rows) -> list[str]:
    return [row["text"] for row in rows]


class TestMove:
    def test_整段平移_行跟着平移同样帧数(self):
        lines = [_line(30, 60, "第一句"), _line(60, 90, "第二句")]

        result = follow_lines(lines, [(30, 90)], [(130, 190)])

        assert _spans(result) == [(130, 160), (160, 190)]
        assert _texts(result) == ["第一句", "第二句"]

    def test_平移时有动画花字的行照样带着(self):
        lines = [_line(30, 60, "第一句", animation="淡入", huazi="强调")]

        result = follow_lines(lines, [(30, 90)], [(130, 190)])

        assert result[0]["animation"] == "淡入"
        assert result[0]["huazi"] == "强调"


class TestStretch:
    def test_拉长_旧行保留_末尾按文案补行(self):
        lines = [_line(30, 60, "用户改过的A"), _line(60, 90, "B")]
        script = _script((30, 60, "脚本A"), (60, 90, "B"), (90, 110, "补的句子"))

        result = follow_lines(lines, [(30, 90)], [(30, 110)], script)

        assert _spans(result) == [(30, 60), (60, 90), (90, 110)]
        assert _texts(result) == ["用户改过的A", "B", "补的句子"]

    def test_拉长但没文案_旧行原样保留不补空行(self):
        lines = [_line(30, 60, "A"), _line(60, 90, "B")]

        result = follow_lines(lines, [(30, 90)], [(30, 110)], None)

        assert _spans(result) == [(30, 60), (60, 90)]
        assert _texts(result) == ["A", "B"]


class TestShrink:
    def test_缩短_行夹到新边界_文字不丢(self):
        lines = [_line(30, 45, "完整句"), _line(45, 90, "被截断的句子")]

        result = follow_lines(lines, [(30, 90)], [(30, 60)])

        assert _spans(result) == [(30, 45), (45, 60)]
        assert _texts(result) == ["完整句", "被截断的句子"]

    def test_夹剩不到十帧的行也不删(self):
        """retime 会按 MIN_CLAMPED_FRAMES 删掉这种残句；follow 要留着文字。"""
        lines = [_line(55, 90, "只夹剩五帧")]

        result = follow_lines(lines, [(30, 90)], [(30, 60)])

        assert _spans(result) == [(55, 60)]
        assert _texts(result) == ["只夹剩五帧"]

    def test_整行落在新区间外的行丢掉(self):
        lines = [_line(30, 45, "留下"), _line(70, 90, "整句在外面")]

        result = follow_lines(lines, [(30, 90)], [(30, 60)])

        assert _texts(result) == ["留下"]


class TestSplit:
    def test_拆分_行按重叠分到左右两段(self):
        lines = [_line(30, 45, "左边"), _line(70, 85, "右边")]

        result = follow_lines(lines, [(30, 90)], [(30, 60), (60, 90)])

        assert _spans(result) == [(30, 45), (70, 85)]
        assert _texts(result) == ["左边", "右边"]

    def test_拆分_没有文案也不丢字(self):
        lines = [_line(30, 45, "左边"), _line(70, 85, "右边")]

        result = follow_lines(lines, [(30, 90)], [(30, 60), (60, 90)], None)

        assert _texts(result) == ["左边", "右边"]


class TestMerge:
    def test_合并_两段的行都保留(self):
        lines = [_line(30, 60, "左句"), _line(60, 90, "右句")]

        result = follow_lines(lines, [(30, 60), (60, 90)], [(30, 90)])

        assert _texts(result) == ["左句", "右句"]
        assert _spans(result) == [(30, 60), (60, 90)]

    def test_合并_相邻同文合成一条(self):
        lines = [_line(30, 60, "同一句"), _line(60, 90, "同一句")]

        result = follow_lines(lines, [(30, 60), (60, 90)], [(30, 90)])

        assert _texts(result) == ["同一句"]
        assert _spans(result) == [(30, 90)]


class TestDelete:
    def test_旧区间被删_那段的行去掉_其它行不动(self):
        lines = [_line(30, 50, "删掉这段"), _line(100, 130, "保留这句")]

        result = follow_lines(lines, [(30, 60), (100, 160)], [(100, 160)])

        assert _texts(result) == ["保留这句"]
        assert _spans(result) == [(100, 130)]

    def test_删中间段_只删被删段的行_其他段原样保留(self):
        """用户 2026-11-28 报的 bug：删一段空镜，别段的字幕/时间都不该被动。"""
        ranges = [(0, 100), (100, 200), (200, 300), (300, 400)]
        lines = [_line(80, 120, "跨接缝A"), _line(150, 180, "保留段B"),
                 _line(220, 260, "被删段C"), _line(320, 360, "保留段D")]
        kept_ranges = [(0, 100), (100, 200), (300, 400)]

        result = follow_lines(lines, ranges, kept_ranges, None)

        assert _texts(result) == ["跨接缝A", "保留段B", "保留段D"]
        assert _spans(result) == [(80, 120), (150, 180), (320, 360)]

    def test_跨接缝的行不无谓夹短(self):
        """两边都是空镜、整行被盖住：不该因为不在"某一段"里就裁到接缝一侧。"""
        lines = [_line(114, 156, "运动的呼吸方法")]

        result = follow_lines(lines, [(0, 123), (123, 245)], [(0, 123), (123, 245)], None)

        assert _spans(result) == [(114, 156)]

    def test_整段平移_跨接缝的行跟着一起平移(self):
        lines = [_line(180, 220, "跨接缝")]

        result = follow_lines(lines, [(100, 200), (200, 300)],
                             [(300, 400), (400, 500)], None)

        assert _spans(result) == [(380, 420)]


class TestNoScript:
    def test_没文案_只映射不补空行(self):
        lines = [_line(30, 40, "只有这一行")]

        result = follow_lines(lines, [(30, 90)], [(30, 90)], None)

        assert _spans(result) == [(30, 40)]


class TestOutOfRangeLines:
    """审计 BUG-2：完全在旧空镜区间外的字幕，空镜怎么写回都不能删。

    那是用户手建在空镜间隙里的字幕（右栏建字幕只允许落在空镜外的空白处才常见），
    以前 `_followed_line` 找不到归属就 return None，写回一次就永久丢字。
    """

    def test_区间外的用户字幕原样保留(self):
        lines = [_line(30, 45, "区间内的"), _line(299, 349, "用户手建的")]

        result = follow_lines(lines, [(30, 90)], [(30, 90)], None)

        assert _texts(result) == ["区间内的", "用户手建的"]
        assert _spans(result) == [(30, 45), (299, 349)]

    def test_区间没变时写回也不丢(self):
        """审计 C1：前端把新建的空镜区间过滤掉后，后端收到的还是原来那几段。"""
        lines = [_line(158, 192, "原片补的"), _line(299, 349, "")]

        result = follow_lines(lines, [(158, 218)], [(158, 218)], None)

        assert _spans(result) == [(158, 192), (299, 349)]

    def test_区间外的行沿用旧_id(self):
        """审计 BUG-5：整轨重排 id 会让前端选中态失效。"""
        result = follow_lines([_line(299, 349, "手建")], [(30, 90)], [(30, 90)], None)

        assert result[0]["id"] == "se_299"


class TestDeletedGapsNotResurrected:
    """审计 BUG-4：补行只补「这次新盖住的画面」，用户删掉的缝不能按文案复活。"""

    def test_拉长时不补旧区间里删出来的缝(self):
        lines = [_line(30, 40, "A")]
        script = _script((30, 40, "脚本A"), (40, 70, "用户删掉的"), (70, 90, "新盖住的"))

        result = follow_lines(lines, [(30, 70)], [(30, 90)], script)

        assert _texts(result) == ["A", "新盖住的"]


class TestFps:
    def test_30fps_平移(self):
        lines = [_line(30, 60, "A")]

        result = follow_lines(lines, [(30, 60)], [(120, 150)], None, fps=30)

        assert _spans(result) == [(120, 150)]

    def test_25fps_拉长补行(self):
        lines = [_line(760, 780, "A"), _line(780, 800, "B")]
        script = _script((760, 780, "A"), (780, 800, "B"), (800, 830, "25fps补的"))

        result = follow_lines(lines, [(760, 800)], [(760, 830)], script, fps=25)

        assert _texts(result) == ["A", "B", "25fps补的"]
        assert _spans(result)[-1] == (800, 830)


class TestWiring:
    """follow 要真的从接口进到 follow_lines（不是只写了个没人调的纯函数）。"""

    def test_请求模型接受_follow(self):
        request = SaveBrollIntervalsRequest(version=1, subtitles_mode="follow")

        assert request.subtitles_mode == MODE_FOLLOW

    def test_请求模型接受_fixed(self):
        request = SaveBrollIntervalsRequest(version=1, subtitles_mode="fixed")

        assert request.subtitles_mode == MODE_FIXED

    def test_未知模式仍然报错(self):
        with pytest.raises(ValidationError):
            SaveBrollIntervalsRequest(version=1, subtitles_mode="bogus")

    def test_接口_follow_分支把字幕平移过去(self, monkeypatch):
        monkeypatch.setattr(apply_subtitles, "script_of_source", lambda *args: None)
        timeline = SimpleNamespace(
            subtitles={"enabled": True, "lines": [_line(30, 60, "跟着走")]},
            is_digital_human=False, base={"asset_id": "sample"}, fps=30)
        brolls = [{"start_frame": 130, "end_frame": 160}]

        subtitles, warning = apply_subtitles.subtitles_for(
            None, timeline, brolls, MODE_FOLLOW, [(30, 60)])

        assert _spans(subtitles["lines"]) == [(130, 160)]
        assert warning == ""


class TestFixedMode:
    """拆段/合段/换素材：覆盖范围没变，字幕数据一个字都不碰。"""

    def test_fixed_字幕原样返回_哪怕新区间把行切开(self, monkeypatch):
        lines = [_line(30, 90, "整句不动", animation="淡入")]
        timeline = SimpleNamespace(
            subtitles={"enabled": True, "style": {"font": "思源黑体"}, "lines": lines},
            is_digital_human=False, base={"asset_id": "sample"}, fps=30)
        monkeypatch.setattr(apply_subtitles, "script_of_source",
                            lambda *args: pytest.fail("fixed 不该去读源片文案"))

        # 新区间 40-60 会把 30-90 这行从中间切开；fixed 不能夹、不能改
        subtitles, warning = apply_subtitles.subtitles_for(
            None, timeline, [{"start_frame": 40, "end_frame": 60}], MODE_FIXED, [(30, 90)])

        assert subtitles["lines"] == lines
        assert (lines[0]["start_frame"], lines[0]["end_frame"]) == (30, 90)
        assert lines[0]["id"] == "se_30"
        assert warning == ""

    def test_fixed_不触发样式量测_enabled保持原值(self, monkeypatch):
        timeline = SimpleNamespace(
            subtitles={"enabled": True, "lines": []},
            is_digital_human=False, base={"asset_id": "sample"}, fps=30)
        monkeypatch.setattr(apply_subtitles, "script_of_source",
                            lambda *args: pytest.fail("fixed 不该去读源片文案"))
        monkeypatch.setattr(apply_subtitles, "_with_measured_style",
                            lambda *args, **kwargs: pytest.fail("fixed 不该量样式"))

        subtitles, warning = apply_subtitles.subtitles_for(
            None, timeline, [{"start_frame": 40, "end_frame": 60}], MODE_FIXED, [(30, 90)])

        assert subtitles["enabled"] is True   # 不按 lines 重新算
        assert subtitles["lines"] == []
        assert warning == ""
