"""SRT 导入/导出接口契约：替换字幕行、乐观锁、附件导出。

导入是"整体替换"：用户就是要用外部准确字幕盖掉画面 OCR 的结果。
样式（style）和开关（enabled）必须保留，不然用户调好的样式会被导入冲掉。
"""

from fastapi.testclient import TestClient

from golden.timeline_fixture import timeline_dict
from server.api import create_app
from server.infra.config import AppConfig
from server.infra.project.files import FileProjectRepository

SRT = """1
00:00:01,000 --> 00:00:02,000
导入一

2
00:00:03,000 --> 00:00:04,000
导入二
"""

OLD_LINES = [{"id": "se_1", "start_frame": 0, "end_frame": 60, "text": "原来 OCR 的字"}]


def client_and_project(tmp_path, timeline=None):
    data = timeline or timeline_dict()
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    repository = FileProjectRepository(config.projects_dir)
    record = repository.create("SRT 测试", data)
    return TestClient(create_app(config, repository=repository)), record


def subtitles_timeline(**overrides) -> dict:
    base = {"enabled": True, "style": {"size_pct": 6.0}, "lines": list(OLD_LINES)}
    base.update(overrides)
    return {**timeline_dict(), "subtitles": base}


def import_srt(client, record, content=SRT, version=None):
    return client.post(f"/api/projects/{record.id}/subtitles/import",
                       json={"version": record.version if version is None else version,
                             "content": content})


class TestImport:
    def test_导入成功替换字幕行(self, tmp_path):
        client, record = client_and_project(tmp_path, subtitles_timeline())

        response = import_srt(client, record)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["version"] == record.version + 1
        assert len(body["lines"]) == 2
        assert body["lines"][0]["source"] == "imported"
        assert body["warnings"] == []

        saved = client.get(f"/api/projects/{record.id}").json()
        assert saved["version"] == record.version + 1
        assert saved["timeline"]["subtitles"]["lines"] == body["lines"]
        assert saved["timeline"]["subtitles"]["style"] == {"size_pct": 6.0}
        assert saved["timeline"]["subtitles"]["enabled"] is True

    def test_时间换算成帧号(self, tmp_path):
        client, record = client_and_project(tmp_path, subtitles_timeline())

        lines = import_srt(client, record).json()["lines"]

        assert [(line["start_frame"], line["end_frame"]) for line in lines] == [
            (30, 60), (90, 120)]

    def test_保留_enabled_false(self, tmp_path):
        client, record = client_and_project(tmp_path,
                                            subtitles_timeline(enabled=False))

        response = import_srt(client, record)

        assert response.status_code == 200, response.text
        saved = client.get(f"/api/projects/{record.id}").json()
        assert saved["timeline"]["subtitles"]["enabled"] is False
        assert len(saved["timeline"]["subtitles"]["lines"]) == 2

    def test_超出成片时长给提醒(self, tmp_path):
        client, record = client_and_project(tmp_path, subtitles_timeline())
        long_srt = "1\n00:00:19,000 --> 00:00:25,000\n超长\n"

        body = import_srt(client, record, long_srt).json()

        assert body["lines"][0]["end_frame"] == 600
        assert any("裁到结尾" in warning for warning in body["warnings"])

    def test_坏_SRT_给_422(self, tmp_path):
        client, record = client_and_project(tmp_path, subtitles_timeline())

        response = import_srt(client, record, "1\n不是时间轴\n文字")

        assert response.status_code == 422
        assert "第 1 个" in response.json()["detail"]

    def test_版本冲突给_409(self, tmp_path):
        client, record = client_and_project(tmp_path, subtitles_timeline())

        response = import_srt(client, record, version=record.version + 1)

        assert response.status_code == 409
        assert response.json()["detail"]["server_version"] == record.version
        saved = client.get(f"/api/projects/{record.id}").json()
        assert saved["timeline"]["subtitles"]["lines"] == OLD_LINES

    def test_工程不存在给_404(self, tmp_path):
        client, _record = client_and_project(tmp_path)

        response = client.post("/api/projects/prj_000000000000/subtitles/import",
                               json={"version": 1, "content": SRT})

        assert response.status_code == 404


class TestExport:
    def test_导出成_srt_附件(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = client.get(f"/api/projects/{record.id}/subtitles/export.srt")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        disposition = response.headers["content-disposition"]
        assert "attachment" in disposition
        assert ".srt" in disposition
        assert "filename*=UTF-8''" in disposition
        assert "00:00:03,333 --> 00:00:05,333" in response.text
        assert "今天这个价格" in response.text


#: 普通工程：空镜区间 [100,160)，下面四行分别覆盖「里面 / 跨接缝 / 前面外 / 后面外」
BROLL = [{"id": "br_1", "start_frame": 100, "end_frame": 160,
          "asset": {"asset_id": "ast_broll", "src_in_frame": 0}}]
SCOPE_LINES = [
    {"id": "s_inside", "start_frame": 110, "end_frame": 150, "text": "空镜里面"},
    {"id": "s_cross", "start_frame": 60, "end_frame": 110, "text": "跨接缝整句"},
    {"id": "s_before", "start_frame": 0, "end_frame": 60, "text": "空镜前面"},
    {"id": "s_after", "start_frame": 200, "end_frame": 260, "text": "空镜后面"},
]


def scope_timeline(*, digital: bool = False, brolls=None) -> dict:
    meta = {"digital_task_id": "dh_test"} if digital else {}
    return {**timeline_dict(),
            "meta": meta,
            "brolls": BROLL if brolls is None else brolls,
            "subtitles": {"enabled": True, "lines": list(SCOPE_LINES)}}


class TestExportScope:
    """P3：SRT 导出显式口径。默认 all 兼容；visible 和出片/预览同源。"""

    def test_默认_scope_all_导出整轨(self, tmp_path):
        client, record = client_and_project(tmp_path, scope_timeline())

        text = client.get(f"/api/projects/{record.id}/subtitles/export.srt").text

        for word in ("空镜里面", "跨接缝整句", "空镜前面", "空镜后面"):
            assert word in text

    def test_scope_visible_只导会烧进画面的行(self, tmp_path):
        client, record = client_and_project(tmp_path, scope_timeline())

        text = client.get(
            f"/api/projects/{record.id}/subtitles/export.srt?scope=visible").text

        assert "空镜里面" in text
        assert "跨接缝整句" in text
        assert "空镜前面" not in text
        assert "空镜后面" not in text

    def test_数字人_visible_仍整轨(self, tmp_path):
        client, record = client_and_project(tmp_path, scope_timeline(digital=True))

        text = client.get(
            f"/api/projects/{record.id}/subtitles/export.srt?scope=visible").text

        assert "空镜前面" in text
        assert "空镜后面" in text

    def test_没有空镜_visible_仍整轨(self, tmp_path):
        client, record = client_and_project(tmp_path, scope_timeline(brolls=[]))

        text = client.get(
            f"/api/projects/{record.id}/subtitles/export.srt?scope=visible").text

        assert "空镜前面" in text
        assert "空镜后面" in text

    def test_非法_scope_给_422_人话(self, tmp_path):
        client, record = client_and_project(tmp_path, scope_timeline())

        response = client.get(
            f"/api/projects/{record.id}/subtitles/export.srt?scope=whatever")

        assert response.status_code == 422
        assert "all" in response.json()["detail"]
        assert "visible" in response.json()["detail"]


    def test_空字幕导出空内容(self, tmp_path):
        client, record = client_and_project(
            tmp_path, subtitles_timeline(lines=[]))

        response = client.get(f"/api/projects/{record.id}/subtitles/export.srt")

        assert response.status_code == 200
        assert response.text == ""

    def test_导入再导出往返(self, tmp_path):
        client, record = client_and_project(tmp_path, subtitles_timeline())
        import_srt(client, record)

        response = client.get(f"/api/projects/{record.id}/subtitles/export.srt")

        text = response.text
        assert text.count("-->") == 2
        assert "00:00:01,000 --> 00:00:02,000" in text
        assert "00:00:03,000 --> 00:00:04,000" in text
        assert "导入一" in text and "导入二" in text
