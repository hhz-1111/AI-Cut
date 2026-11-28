"""撤销/重做回写字幕快照：删除区间→撤销后，被删的字幕行必须一起回来。"""

from test_api_broll_intervals import (
    app_of,
    interval,
    old_broll,
    saved_timeline,
    subtitle_line,
    timeline_with,
    write_materials,
)

MATERIAL = "普拉提/利益点/m1"


def project_of(client, record):
    return client.get(f"/api/projects/{record.id}").json()


def post(client, record, intervals, *, mode="keep", restore=None, version=None):
    version = project_of(client, record)["version"] if version is None else version
    return client.post(
        f"/api/projects/{record.id}/broll-intervals",
        json={"version": version, "intervals": intervals,
              "subtitles_mode": mode, "subtitles_restore": restore})


def test_删除区间再撤销_字幕整份回来(tmp_path):
    lines = [subtitle_line(30, 45, "手动A"), subtitle_line(45, 60, "手动B")]
    client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)], lines=lines))
    write_materials(tmp_path / "library", MATERIAL)
    before = project_of(client, record)["timeline"]["subtitles"]

    # 删除这一段（follow 会把该段行删掉）
    response = post(client, record, [], mode="follow")
    assert response.status_code == 200, response.text
    assert saved_timeline(client, record)["subtitles"]["lines"] == []

    # 撤销：区间回写 + 字幕快照整份回写
    response = post(client, record, [interval(30, 60, MATERIAL)], mode="follow",
                    restore=before)
    assert response.status_code == 200, response.text
    saved = saved_timeline(client, record)["subtitles"]
    assert saved["lines"] == before["lines"]
    assert saved["enabled"] is True


def test_快照优先于模式_不被重算(tmp_path):
    """哪怕传了 follow/retime，只要带快照就原样落盘（行时间不被夹）。"""
    lines = [subtitle_line(10, 30, "区间外的行"), subtitle_line(30, 45, "正常行")]
    client, record = app_of(tmp_path, timeline_with([old_broll(30, 60)], lines=lines))
    write_materials(tmp_path / "library", MATERIAL)
    before = project_of(client, record)["timeline"]["subtitles"]

    response = post(client, record, [interval(30, 60, MATERIAL)], mode="follow",
                    restore=before)

    assert response.status_code == 200, response.text
    assert saved_timeline(client, record)["subtitles"]["lines"] == before["lines"]
