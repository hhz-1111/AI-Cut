"""识别当前空镜段字幕（POST /projects/{id}/subtitles/detect）：只读、缓存优先。

不调模型、不花钱：源片文案缓存用临时文件打桩（和 broll-intervals 字幕测试同一套做法）。
"""

from server.api import apply_support
from server.domain.video.script import Caption, VideoScript
from server.infra.video.script_reader import save_scripts

from test_api_broll_intervals import app_of, subtitle_line, timeline_with

ASSET = "sample_v01"


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id=ASSET, captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text)
        for start, end, text in rows))


def patch_scripts(monkeypatch, tmp_path, script: VideoScript | None) -> None:
    """把接口读的文案缓存指到临时文件（不碰真实 workspace）。"""
    path = tmp_path / "video_scripts.json"
    if script is not None:
        save_scripts(path, {ASSET: script})
    monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", path)


def post_detect(client, record, start: int, end: int):
    return client.post(
        f"/api/projects/{record.id}/subtitles/detect",
        json={"start_frame": start, "end_frame": end})


def timeline_30fps(duration: int = 300, **base) -> dict:
    data = timeline_with(duration=duration)
    data["base"] = {"asset_id": ASSET, **base}
    return data


class TestDetectLines:
    def test_有缓存_按区间返回且不带_id(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with(
            (30, 60, "第一句"), (60, 90, "第二句")))

        response = post_detect(client, record, 30, 90)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["reason"] == ""
        assert body["warnings"] == []
        assert [(row["start_frame"], row["end_frame"], row["text"])
                for row in body["lines"]] == [(30, 60, "第一句"), (60, 90, "第二句")]
        assert all("id" not in row for row in body["lines"])

    def test_跨句边界_开头整句烧_结尾跨界整句不烧(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with(
            (30, 60, "第一句"), (60, 90, "第二句"), (90, 120, "第三句")))

        response = post_detect(client, record, 45, 100)

        assert response.status_code == 200, response.text
        rows = response.json()["lines"]
        # 第一句开头被切：从 45 完整烧到 60；第二句保留；第三句超出块尾 20 帧 → 整句不烧；
        # 块内最后一条完整句拉到块尾（文字不动）。
        assert [(row["start_frame"], row["end_frame"], row["text"]) for row in rows] == [
            (45, 60, "第一句"), (60, 100, "第二句")]

    def test_工程帧率与源片不同_按源帧换工程帧(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps(source_fps="25"))
        # 源片 25fps 的 25~50 帧 = 工程 30fps 的 30~60 帧
        patch_scripts(monkeypatch, tmp_path, script_with((25, 50, "25帧原句")))

        response = post_detect(client, record, 30, 60)

        assert response.status_code == 200, response.text
        rows = response.json()["lines"]
        assert [(row["start_frame"], row["end_frame"], row["text"]) for row in rows] == [
            (30, 60, "25帧原句")]

    def test_区间超出片尾_截断并给提醒(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with((250, 290, "尾句")))

        response = post_detect(client, record, 250, 999)

        assert response.status_code == 200, response.text
        body = response.json()
        rows = body["lines"]
        assert rows and rows[-1]["end_frame"] == 300
        assert any("截断" in warning for warning in body["warnings"])


class TestEmptyResults:
    def test_没缓存_reason_no_script_不报错(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, None)

        response = post_detect(client, record, 30, 90)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["lines"] == []
        assert body["reason"] == "no_script"
        assert any("重新分析" in warning for warning in body["warnings"])

    def test_有缓存但区间没字_reason_no_lines(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "前面有字")))

        response = post_detect(client, record, 150, 200)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["lines"] == []
        assert body["reason"] == "no_lines"
        assert any("没有字幕" in warning for warning in body["warnings"])


    def test_没有源片_200_reason_no_script(self, tmp_path, monkeypatch):
        timeline = timeline_with()
        timeline["base"] = {}
        client, record = app_of(tmp_path, timeline)
        patch_scripts(monkeypatch, tmp_path, None)

        response = post_detect(client, record, 30, 90)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["lines"] == []
        assert body["reason"] == "no_script"
        assert any("还没指定源片" in warning for warning in body["warnings"])


class TestRejects:
    def test_有剪辑切点_422_人话(self, tmp_path, monkeypatch):
        timeline = timeline_with(duration=200)
        timeline["base"] = {"asset_id": ASSET, "clips": [
            {"timeline_start": 0, "timeline_end": 100,
             "source_in": 0, "source_out": 100},
            {"timeline_start": 100, "timeline_end": 200,
             "source_in": 150, "source_out": 250},
        ]}
        client, record = app_of(tmp_path, timeline)
        patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "有字")))

        response = post_detect(client, record, 30, 60)

        assert response.status_code == 422, response.text
        assert "剪辑切点" in response.json()["detail"]

    def test_负数起点_422(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "有字")))

        response = post_detect(client, record, -1, 60)

        assert response.status_code == 422, response.text
        assert "负数" in response.json()["detail"]

    def test_起止反了_422(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "有字")))

        response = post_detect(client, record, 60, 60)

        assert response.status_code == 422, response.text
        assert "起止反了" in response.json()["detail"]

    def test_区间不在成片里_422(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, timeline_30fps())
        patch_scripts(monkeypatch, tmp_path, script_with((300, 330, "有字")))

        response = post_detect(client, record, 300, 330)

        assert response.status_code == 422, response.text
        assert "不在成片里" in response.json()["detail"]


def test_只读_不写时间轴不涨版本(tmp_path, monkeypatch):
    client, record = app_of(tmp_path, timeline_with(
        lines=[subtitle_line(0, 10, "已有字幕")]))
    patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "识别出来的")))
    before = client.get(f"/api/projects/{record.id}").json()

    response = post_detect(client, record, 30, 60)

    assert response.status_code == 200, response.text
    after = client.get(f"/api/projects/{record.id}").json()
    assert after["version"] == before["version"]
    assert after["timeline"]["subtitles"] == before["timeline"]["subtitles"]
