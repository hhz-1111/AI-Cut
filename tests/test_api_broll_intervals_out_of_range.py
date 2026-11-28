"""审计 BUG-2 / BUG-4 / BUG-5 的接口级回归：空镜写回不能删区间外的用户字幕。

真实鼠标审计里最严重的是 BUG-2：用户在空镜间隙（299 帧）手建一条字幕，
只要拖一次任意空镜边界，follow/retime/keep 重算时就把这条字幕静默删掉，
刷新也回不来（后端确实存了"没有这条"）。这里从 HTTP 接口一路验到落盘文件。
"""

from test_api_broll_intervals import (
    app_of,
    interval,
    old_broll,
    post_intervals,
    saved_timeline,
    subtitle_line,
    timeline_with,
    write_materials,
)

MATERIAL = "普拉提/利益点/m1"
SCRIPT_KEY = "sample_v01"


def _script_with(*rows):
    from server.domain.video.script import Caption, VideoScript

    return VideoScript(asset_id=SCRIPT_KEY, captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


def _patch_scripts(monkeypatch, tmp_path, script):
    from server.api import apply_support
    from server.infra.video.script_reader import save_scripts

    path = tmp_path / "video_scripts.json"
    save_scripts(path, {SCRIPT_KEY: script})
    monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", path)


class TestOutOfRangeLines:
    """审计 BUG-2：完全在旧空镜区间外的字幕，任何空镜写回都不能删。"""

    def _timeline(self):
        return timeline_with([old_broll(30, 60)], lines=[
            subtitle_line(0, 10, "空镜外的"), subtitle_line(30, 45, "区间内的")])

    def test_follow_写回保留区间外的用户字幕(self, tmp_path):
        client, record = app_of(tmp_path, self._timeline())
        write_materials(tmp_path / "library", MATERIAL)

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)],
                                  mode="follow")

        assert response.status_code == 200, response.text
        lines = saved_timeline(client, record)["subtitles"]["lines"]
        assert [(row["text"], row["start_frame"], row["end_frame"]) for row in lines] == [
            ("空镜外的", 0, 10), ("区间内的", 30, 45)]

    def test_retime_写回保留区间外的用户字幕(self, tmp_path):
        client, record = app_of(tmp_path, self._timeline())
        write_materials(tmp_path / "library", MATERIAL)

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)],
                                  mode="retime")

        assert response.status_code == 200, response.text
        assert [row["text"] for row in saved_timeline(client, record)["subtitles"]["lines"]] == [
            "空镜外的", "区间内的"]

    def test_keep_写回保留区间外的用户字幕(self, tmp_path):
        client, record = app_of(tmp_path, self._timeline())
        write_materials(tmp_path / "library", MATERIAL)

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)])

        assert response.status_code == 200, response.text
        assert [row["text"] for row in saved_timeline(client, record)["subtitles"]["lines"]] == [
            "空镜外的", "区间内的"]

    def test_区间外的行沿用旧_id(self, tmp_path):
        """审计 BUG-5：写回后 id 不能重排，否则前端选中态/外部引用都漂。"""
        manual = {"id": "sub_manual_1", "start_frame": 0, "end_frame": 10,
                  "text": "手建的"}
        client, record = app_of(tmp_path,
                                timeline_with([old_broll(30, 60)], lines=[manual]))
        write_materials(tmp_path / "library", MATERIAL)

        post_intervals(client, record, [interval(30, 60, MATERIAL)], mode="follow")

        lines = saved_timeline(client, record)["subtitles"]["lines"]
        assert [row["id"] for row in lines] == ["sub_manual_1"]


class TestDeletedGapsNotResurrected:
    """审计 BUG-4：补行只补这次新盖住的画面，用户删出来的缝不能按文案复活。"""

    def _timeline(self):
        return timeline_with([old_broll(30, 60)],
                             lines=[subtitle_line(30, 40, "手打的")])

    def test_retime_拖长边界不复活删出来的缝(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, self._timeline())
        write_materials(tmp_path / "library", MATERIAL)
        _patch_scripts(monkeypatch, tmp_path, _script_with(
            (30, 40, "脚本A"), (40, 60, "用户删掉的"), (60, 90, "新盖住的")))

        response = post_intervals(client, record, [interval(30, 90, MATERIAL)],
                                  mode="retime")

        assert response.status_code == 200, response.text
        assert [row["text"] for row in saved_timeline(client, record)["subtitles"]["lines"]] == [
            "手打的", "新盖住的"]

    def test_follow_拖长边界不复活删出来的缝(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, self._timeline())
        write_materials(tmp_path / "library", MATERIAL)
        _patch_scripts(monkeypatch, tmp_path, _script_with(
            (30, 40, "脚本A"), (40, 60, "用户删掉的"), (60, 90, "新盖住的")))

        response = post_intervals(client, record, [interval(30, 90, MATERIAL)],
                                  mode="follow")

        assert response.status_code == 200, response.text
        assert [row["text"] for row in saved_timeline(client, record)["subtitles"]["lines"]] == [
            "手打的", "新盖住的"]
