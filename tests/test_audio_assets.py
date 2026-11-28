"""音频资产：素材库能收音频、音乐库接口能列出来、而且音频绝不混进空镜素材。

用户 2026-11-14 拍板：音乐素材由用户自己往素材库上传 mp3；音频只属于「音乐库」
（`library/音乐库/音乐|音效/`），不参与配镜，也不该出现在空镜列表里。
用例里造的是真音频文件（ffmpeg 生成 1.2 秒正弦波），不走假字节 —— 探测要真读文件。
"""

import subprocess

import pytest
from fastapi.testclient import TestClient

from server.api.app import create_app
from server.domain.video.project import ProjectCatalog
from server.infra.config import AppConfig
from server.infra.media import LocalLibrary, find_ffmpeg

PROJECT = "普拉提"
CATALOG = {
    "projects": [
        {"id": PROJECT, "categories": {"利益点": {"note": "身材体态变化"}}},
    ]
}
AUDIO_PROJECT = "音乐库"
MUSIC = "音乐"
SFX = "音效"

#: 造出来的音频时长（秒）。断言用，别和 _make_audio 的实际参数脱节。
AUDIO_SEC = 1.2


def _config(root) -> AppConfig:
    """测试不调模型：key 留空；目录全在 tmp_path 下。"""
    return AppConfig(projects_dir=root / "projects", library_dir=root / "library",
                     output_dir=root / "output",
                     projects=ProjectCatalog.from_dict(CATALOG), vision_api_key="")


@pytest.fixture
def app_root(tmp_path):
    return tmp_path / "app"


@pytest.fixture
def client(app_root) -> TestClient:
    return TestClient(create_app(_config(app_root)))


def _make_audio(target, seconds: float = AUDIO_SEC, hz: int = 440):
    """造一段真音频（wav）。没 ffmpeg 就跳过 —— 别用假字节骗探测器。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi",
               "-i", f"sine=frequency={hz}:duration={seconds}:sample_rate=44100",
               "-c:a", "pcm_s16le", str(target)]
    try:
        subprocess.run(command, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"造不出测试音频，跳过：{exc}")
    return target


def _stage(client: TestClient, source, name: str = "钢琴曲.wav",
           project: str = AUDIO_PROJECT) -> dict:
    with source.open("rb") as handle:
        response = client.post("/api/staging/materials", data={"project": project},
                               files={"file": (name, handle, "audio/wav")})
    assert response.status_code == 201, response.text
    return response.json()


def _confirm(client: TestClient, staging_id: str, category: str,
             project: str = AUDIO_PROJECT):
    return client.post("/api/staging/materials/confirm",
                       json={"project": project, "uploader": "测试",
                             "items": [{"staging_id": staging_id,
                                        "category": category}]})


def _put_audio(root, category: str, name: str, seconds: float = AUDIO_SEC):
    """直接往库里放一条音频（等价于用户确认上传之后的落点）。"""
    return _make_audio(root / "library" / AUDIO_PROJECT / category / name, seconds)


class TestAudioIngest:
    """上传链路必须真收音频，不是只有 media_index 层能认。"""

    def test_上传音频进暂存区_不抽缩略图(self, client, app_root):
        row = _stage(client, _make_audio(app_root / "src" / "a.wav"))

        assert row["thumb_url"] == "", "音频没有首帧，不该给缩略图地址"
        assert row["suggested_category"] == MUSIC
        assert LocalLibrary.scan(app_root / "library").keys() == [], "确认之前不该进库"

    def test_确认后落到音乐库的对应分类(self, client, app_root):
        row = _stage(client, _make_audio(app_root / "src" / "a.wav"))

        response = _confirm(client, row["staging_id"], MUSIC)

        assert response.status_code == 200, response.text
        result = response.json()
        assert not result["failed"], result["failed"]
        assert (app_root / "library" / AUDIO_PROJECT / MUSIC / "钢琴曲.wav").is_file()

    def test_音效也进得去(self, client, app_root):
        row = _stage(client, _make_audio(app_root / "src" / "b.wav"), name="叮咚.wav")

        assert _confirm(client, row["staging_id"], SFX).status_code == 200
        assert (app_root / "library" / AUDIO_PROJECT / SFX / "叮咚.wav").is_file()

    def test_分类不是音乐音效就整批不动(self, client, app_root):
        row = _stage(client, _make_audio(app_root / "src" / "c.wav"))

        response = _confirm(client, row["staging_id"], "利益点")

        assert response.status_code == 422
        assert MUSIC in response.json()["detail"]
        assert client.get(f"/api/staging/materials?project={AUDIO_PROJECT}").json(), \
            "校验失败时暂存的文件不能丢"

    def test_media_index_认得出音频(self, client, app_root):
        _put_audio(app_root, MUSIC, "a.wav")
        state = client.app.state
        entry = LocalLibrary.scan(state.config.library_dir).entries()[0]

        info = state.media_index.info_of(entry)

        assert info is not None
        assert info["has_video"] is False and info["has_audio"] is True
        assert abs(info["duration_sec"] - AUDIO_SEC) < 0.05


class TestAudioLibrary:
    """音乐库接口：按「音乐 / 音效」两类列，给试听地址。"""

    @pytest.fixture
    def two_kinds(self, app_root):
        _put_audio(app_root, MUSIC, "轻音乐.wav")
        _put_audio(app_root, SFX, "叮咚.wav", seconds=0.5)
        return app_root

    def test_不传分类就两类都给(self, client, two_kinds):
        response = client.get("/api/audio", params={"fps": "30"})

        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert sorted(item["category"] for item in items) == ["music", "sfx"]

    def test_按分类过滤(self, client, two_kinds):
        items = client.get("/api/audio", params={"fps": "30", "category": "sfx"}).json()["items"]

        assert [item["title"] for item in items] == ["叮咚"]

    def test_字段够前端用(self, client, two_kinds):
        items = client.get("/api/audio", params={"fps": "30", "category": "music"}).json()["items"]

        item = items[0]
        assert item["filename"] == "轻音乐.wav"
        assert item["title"] == "轻音乐"
        assert item["tags"] == [], "没有情绪标签数据源，就该是空数组"
        assert abs(item["duration_sec"] - AUDIO_SEC) < 0.05
        assert item["duration_frames"] == round(item["duration_sec"] * 30)
        assert item["url"].endswith("/file")

    def test_duration_frames_按请求的帧率换算(self, client, two_kinds):
        music = client.get("/api/audio", params={"fps": "30", "category": "music"}).json()
        items = client.get("/api/audio", params={"fps": "25", "category": "music"}).json()

        assert items["items"][0]["duration_frames"] == round(
            music["items"][0]["duration_sec"] * 25)

    def test_试听地址能直接播(self, client, two_kinds):
        item = client.get("/api/audio", params={"fps": "30", "category": "music"}).json()["items"][0]

        response = client.get(item["url"])

        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("audio/")
        assert len(response.content) > 1000, "试听文件不该是空的"

    def test_分类写错要说人话(self, client, two_kinds):
        response = client.get("/api/audio", params={"category": "bgm"})

        assert response.status_code == 422
        assert "music" in response.json()["detail"]

    def test_不是音乐库的文件不给试听(self, client, app_root):
        response = client.get("/api/audio/ast_base/file")

        assert response.status_code == 404

    def test_直接丢在音乐库根下的文件也认(self, client, app_root):
        """用户习惯把 mp3 直接拖到 library/音乐库 下，不一定会先建「音乐/音效」子目录。"""
        _make_audio(app_root / "library" / AUDIO_PROJECT / "夏日清爽.wav")
        _make_audio(app_root / "library" / AUDIO_PROJECT / "叮咚音效.wav", seconds=0.5)

        items = client.get("/api/audio", params={"fps": "30"}).json()["items"]

        kinds = {item["title"]: item["category"] for item in items}
        assert kinds == {"夏日清爽": "music", "叮咚音效": "sfx"}
        for item in items:
            assert client.get(item["url"]).status_code == 200, "根目录的音频也要能试听"

    def test_音乐库下不认识的其他子目录不混进来(self, client, app_root):
        _make_audio(app_root / "library" / AUDIO_PROJECT / "临时" / "别的东西.wav")

        assert client.get("/api/audio", params={"fps": "30"}).json()["items"] == []


class TestAudioNotMaterial:
    """铁律：音频不能混进空镜/素材候选，只能从音乐库接口出。"""

    def test_音频不进素材库空镜列表(self, client, app_root):
        _put_audio(app_root, MUSIC, "轻音乐.wav")

        assert client.get("/api/library/materials").json()["items"] == []
        assert client.get("/api/materials").json() == []
        assert client.get("/api/assets").json() == []
        assert client.get("/api/library").json()["total"] == 0

    def test_音频不参与配镜候选(self, client, app_root):
        """配镜只看空镜分类；音乐库不登记进 projects.json，所以一条都不该挑到。"""
        _put_audio(app_root, MUSIC, "轻音乐.wav")
        state = client.app.state

        found = [entry for entry in LocalLibrary.scan(state.config.library_dir).entries()
                 if state.config.projects.by_id(entry.project)]

        assert found == []


class TestAudioWaveform:
    """音频块要画波形：复用 infra 的 waveform_of，返回结构和 /api/media/{id}/waveform 一致。"""

    def test_波形长度等于_bins_时长对得上(self, client, app_root):
        _put_audio(app_root, MUSIC, "轻音乐.wav")

        payload = client.get("/api/audio/音乐库/音乐/轻音乐/waveform",
                             params={"bins": "200"}).json()

        assert payload["bins"] == 200
        assert len(payload["peaks"]) == 200
        assert all(-1.0 <= value <= 1.0 for pair in payload["peaks"] for value in pair)
        assert abs(payload["duration_sec"] - AUDIO_SEC) < 0.05

    def test_不传_bins_用默认精度(self, client, app_root):
        _put_audio(app_root, MUSIC, "轻音乐.wav")

        payload = client.get("/api/audio/音乐库/音乐/轻音乐/waveform").json()

        assert payload["bins"] == 2000
        assert len(payload["peaks"]) == 2000

    def test_直接丢在根目录的音效也能出波形(self, client, app_root):
        _make_audio(app_root / "library" / AUDIO_PROJECT / "叮咚音效.wav", seconds=0.5)

        response = client.get("/api/audio/音乐库/叮咚音效/waveform", params={"bins": "200"})

        assert response.status_code == 200, response.text
        assert len(response.json()["peaks"]) == 200

    def test_bins_越界要说人话(self, client, app_root):
        _put_audio(app_root, MUSIC, "轻音乐.wav")
        url = "/api/audio/音乐库/音乐/轻音乐/waveform"

        for bins in ("100", "30000"):
            response = client.get(url, params={"bins": bins})
            assert response.status_code == 422
            assert "200" in response.json()["detail"]

    def test_非音乐库的资产不给波形(self, client, app_root):
        _make_audio(app_root / "library" / PROJECT / "利益点" / "混进来的.wav")

        response = client.get("/api/audio/普拉提/利益点/混进来的/waveform")

        assert response.status_code == 404
        assert "音乐库" in response.json()["detail"]

    def test_不存在的资产_404(self, client, app_root):
        assert client.get("/api/audio/音乐库/不存在/waveform").status_code == 404
