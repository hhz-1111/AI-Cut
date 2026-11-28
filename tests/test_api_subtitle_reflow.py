"""字幕断句重排接口：只算不存，给编辑器预览/改草稿用。

不碰 ffmpeg、不调模型，纯接口契约：changed 语义、fps 默认值、坏输入 422。
"""

from fastapi.testclient import TestClient

from golden.timeline_fixture import timeline_dict
from server.api import create_app
from server.infra.config import AppConfig
from server.infra.project.files import FileProjectRepository

# 22 个中文字：16 格上限下会拆成 16 + 6 两段
LONG_TEXT = "今天我们来练习一个非常重要的动作大家跟我一起做"


def client_and_project(tmp_path, fps: str = "30"):
    data = timeline_dict()
    data["fps"] = fps
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    repository = FileProjectRepository(config.projects_dir)
    record = repository.create("断句重排", data)
    return TestClient(create_app(config, repository=repository)), record


def subtitle_line(text=LONG_TEXT, start=0, end=300, line_id="se_1", **extra):
    return {"id": line_id, "start_frame": start, "end_frame": end,
            "text": text, **extra}


def post(client, record, body):
    return client.post(f"/api/projects/{record.id}/subtitles/reflow", json=body)


class TestReflow:
    def test_长句重排_changed_为_true(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": [subtitle_line()], "fps": "30"})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["changed"] is True
        assert len(body["lines"]) == 2
        assert "".join(line["text"] for line in body["lines"]) == LONG_TEXT
        assert body["lines"][0]["start_frame"] == 0
        assert body["lines"][-1]["end_frame"] == 300

    def test_短句没变化_changed_为_false(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": [subtitle_line("短句", 0, 60)]})

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["changed"] is False
        assert body["lines"] == [subtitle_line("短句", 0, 60)]

    def test_空行列表(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": []})

        assert response.status_code == 200
        assert response.json() == {"lines": [], "changed": False}

    def test_不写时间轴(self, tmp_path):
        client, record = client_and_project(tmp_path)
        before = client.get(f"/api/projects/{record.id}").json()

        post(client, record, {"lines": [subtitle_line()]})

        after = client.get(f"/api/projects/{record.id}").json()
        assert after["version"] == before["version"]
        assert after["timeline"]["subtitles"] == before["timeline"]["subtitles"]

    def test_保留样式字段(self, tmp_path):
        client, record = client_and_project(tmp_path)
        styled = subtitle_line(color="#F8DF11", style_override={"size": 2},
                               pos_override={"x": 0.5})

        body = post(client, record, {"lines": [styled]}).json()

        for line in body["lines"]:
            assert line["color"] == "#F8DF11"
            assert line["style_override"] == {"size": 2}
            assert line["pos_override"] == {"x": 0.5}


class TestFps:
    def test_不传_fps_用工程帧率(self, tmp_path):
        """工程 60fps 时最短段变 12 帧：20 帧的区间拆不动，保持原样。"""
        client, record = client_and_project(tmp_path, fps="60")

        body = post(client, record, {"lines": [subtitle_line(end=20)]}).json()

        assert body["changed"] is False
        assert len(body["lines"]) == 1

    def test_显式传_fps_覆盖工程帧率(self, tmp_path):
        client, record = client_and_project(tmp_path, fps="60")

        body = post(client, record,
                    {"lines": [subtitle_line(end=20)], "fps": "30"}).json()

        assert body["changed"] is True
        assert len(body["lines"]) == 2

    def test_帧率看不懂给_422(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": [], "fps": "不是帧率"})

        assert response.status_code == 422
        assert "帧率" in response.json()["detail"]


class TestValidation:
    def test_起止反了给_422(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record,
                        {"lines": [subtitle_line(start=100, end=100)]})

        assert response.status_code == 422
        assert "起止" in response.text

    def test_缺字段给_422(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": [{"id": "se_1"}]})

        assert response.status_code == 422

    def test_工程不存在给_404(self, tmp_path):
        client, _record = client_and_project(tmp_path)

        response = client.post("/api/projects/prj_000000000000/subtitles/reflow",
                               json={"lines": []})

        assert response.status_code == 404


STIFF_TEXT = "每天坐在办公室里腰和肩颈越来越僵硬其实只要每天坚持拉伸就能缓解酸痛"
# 前端 Intl.Segmenter 分出的词边界（各词开头在 STIFF_TEXT 里的下标）
STIFF_WORD_CUTS = [2, 4, 7, 8, 9, 10, 12, 15, 17, 19, 21, 23, 25, 27, 29, 31]


class TestWordCuts:
    def test_透传词边界_不拆开僵硬(self, tmp_path):
        client, record = client_and_project(tmp_path)
        lines = [subtitle_line(STIFF_TEXT, end=340)]

        response = post(client, record, {"lines": lines,
                                         "word_cuts": [STIFF_WORD_CUTS]})

        assert response.status_code == 200, response.text
        result = response.json()["lines"]
        assert "".join(line["text"] for line in result) == STIFF_TEXT
        assert any("僵硬" in line["text"] for line in result)
        assert not any(line["text"].endswith("僵") for line in result)

    def test_不传提示时保持旧行为(self, tmp_path):
        client, record = client_and_project(tmp_path)
        lines = [subtitle_line(STIFF_TEXT, end=340)]

        result = post(client, record, {"lines": lines}).json()["lines"]

        assert any(line["text"].endswith("僵") for line in result)

    def test_提示条数不足也安全(self, tmp_path):
        client, record = client_and_project(tmp_path)
        lines = [subtitle_line("短句", 0, 60),
                 subtitle_line(STIFF_TEXT, 60, 400, line_id="se_2")]

        response = post(client, record, {"lines": lines, "word_cuts": [[2, 4]]})

        assert response.status_code == 200, response.text
        assert "".join(line["text"] for line in response.json()["lines"]) == \
            "短句" + STIFF_TEXT

    def test_word_cuts_不是二维数组给_422(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": [], "word_cuts": "bad"})

        assert response.status_code == 422

    def test_word_cuts_内层不是整数给_422(self, tmp_path):
        client, record = client_and_project(tmp_path)

        response = post(client, record, {"lines": [subtitle_line()],
                                         "word_cuts": [["not-an-int"]]})

        assert response.status_code == 422
