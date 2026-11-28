"""P1 字幕止血的回归测试：重复行去重、半句裁剪、bridge 顺序、重建失败提醒。

每一条都对着一个真实故障：
  · 相邻同文在 keep/补生成两条路上对不齐 → 同一句在同一位置烧两遍；
  · keep 只保留不裁剪 → 旧行超出替换区间，烧到原片上重影；
  · bridge 在合并之后跑 → 3~15 帧的小缝被接上后没人再合并，紧贴两条同文；
  · 重建字幕失败被静默吞掉 → 成片用旧字幕，用户不知道。
"""

from types import SimpleNamespace

from server.api import export_job
from server.domain.video.script import Caption, VideoScript
from server.domain.video.subtitle_plan import (
    MODE_KEEP,
    keep_lines_in_ranges,
    merge_lines,
    subtitle_lines,
    subtitle_work,
)


def line(start: int, end: int, text: str) -> dict:
    return {"id": f"se_{start}", "start_frame": start, "end_frame": end, "text": text}


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


class TestMergeLinesDedupe:
    """keep 行和补生成行合成一条轨时，相邻同文必须只留一条。"""

    def test_相接的同文合并成一条并保留更长覆盖(self):
        merged = merge_lines([line(100, 120, "从事普拉提教学")],
                             [line(120, 140, "从事普拉提教学")])

        assert [row["text"] for row in merged] == ["从事普拉提教学"]
        assert [(row["start_frame"], row["end_frame"]) for row in merged] == [(100, 140)]
        # 保留行沿用旧 id（审计 BUG-5），不再整轨重排成 se_1
        assert [row["id"] for row in merged] == ["se_100"]

    def test_重叠的同文也合并(self):
        merged = merge_lines([line(100, 130, "体态更加挺拔")],
                             [line(120, 150, "体态更加挺拔")])

        assert len(merged) == 1
        assert (merged[0]["start_frame"], merged[0]["end_frame"]) == (100, 150)

    def test_间隔超过两帧不合并(self):
        """间隔大 = 真的隔了几秒又说了一遍，合了就是丢字。"""
        merged = merge_lines([line(100, 120, "练起来")], [line(130, 150, "练起来")])

        assert [row["text"] for row in merged] == ["练起来", "练起来"]

    def test_间隔正好两帧仍合并(self):
        merged = merge_lines([line(100, 120, "练起来")], [line(122, 140, "练起来")])

        assert len(merged) == 1


class TestKeepLinesClamped:
    """keep 保留的行也要夹进替换区间，不能烧到原片上。"""

    def test_跨出区间末尾的半句被裁短(self):
        kept = keep_lines_in_ranges([line(80, 120, "半句")], [(100, 140)])

        assert [(row["start_frame"], row["end_frame"]) for row in kept] == [(100, 120)]

    def test_完全在区间外丢掉(self):
        assert keep_lines_in_ranges([line(0, 50, "片头")], [(100, 140)]) == []

    def test_文字和逐字时间原样保留(self):
        edited = {"id": "se_1", "start_frame": 80, "end_frame": 120, "text": "手打的",
                  "char_times": [{"frame": 80}], "locked": True}

        kept = keep_lines_in_ranges([edited], [(100, 140)])

        assert kept[0]["text"] == "手打的"
        assert kept[0]["char_times"] == [{"frame": 80}]
        assert kept[0]["locked"] is True
        assert kept[0]["start_frame"] == 100

    def test_夹进最长的一段_空出来的区间要补(self):
        """一条行横跨两区间时夹进「夹完最长」的那段（不再取第一个命中的），另一段补生成。"""
        work = subtitle_work(MODE_KEEP, [line(80, 160, "跨两段")],
                             [(60, 100), (100, 140)])

        assert [(row["start_frame"], row["end_frame"]) for row in work.keep] == [(100, 140)]
        assert (60, 100) in work.regenerate

    def test_keep_only_路径也要清掉相邻同文(self):
        """没有补生成行时不会走 merge_lines，旧工程的重复行只能在这里清。"""
        work = subtitle_work(MODE_KEEP,
                             [line(100, 120, "同句"), line(120, 140, "同句")],
                             [(100, 140)])

        assert len(work.keep) == 1
        assert (work.keep[0]["start_frame"], work.keep[0]["end_frame"]) == (100, 140)


class TestBoundaryHalfSentences:
    """块边界处不烧半句（用户 2026-11-14 选的 C）。

    结尾被切的那句整句不烧（原片画面上还有整句，烧了就重复）；
    下一块开头如果接着这句，就**从块起点完整烧**，视觉上是连续的。
    """

    def test_结尾被切的那句不烧_下一块开头完整烧(self):
        lines = subtitle_lines(script_with((100, 160, "更不会伤关节")),
                               [(100, 145), (150, 160)], fps=30)

        assert [(row["text"], row["start_frame"], row["end_frame"])
                for row in lines] == [("更不会伤关节", 150, 160)]

    def test_两块之间的大空档不接_只烧后一块(self):
        """中间隔着原片 20 帧：把前一块的字幕接过去就是烧在没替换的画面上。"""
        lines = subtitle_lines(script_with((100, 200, "更不会伤关节")),
                               [(100, 140), (160, 200)], fps=30)

        assert [(row["text"], row["start_frame"], row["end_frame"])
                for row in lines] == [("更不会伤关节", 160, 200)]


class _FakeRepository:
    def __init__(self) -> None:
        self.output = {"warnings": ["原有提醒"]}

    def get(self, project_id: str):
        return SimpleNamespace(output=dict(self.output))

    def set_output(self, project_id: str, output: dict) -> None:
        self.output = output


def test_重建失败的原因要进任务结果和成片提醒(monkeypatch):
    """重建失败不能静默：任务结果和成片元数据都要带一句人话。"""

    def boom(*args, **kwargs):
        raise RuntimeError("没读到这条片子的文案")

    monkeypatch.setattr(export_job.apply_flow, "rebuild_subtitles_to_timeline", boom)
    state = SimpleNamespace(repository=_FakeRepository())

    rebuilt, note = export_job._rebuild(state, "prj_1", 7)

    assert "字幕没重建成功" in note
    assert "旧字幕行" in note
    assert note in rebuilt["warnings"]
    rendered = SimpleNamespace(warnings=["原有提醒"])
    export_job._note_rebuild_failure(state, "prj_1", rendered, note)
    assert note in rendered.warnings
    assert state.repository.output["warnings"] == ["原有提醒", note]
