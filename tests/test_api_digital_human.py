"""数字人路由：形象 → Fish 音色 → 音频确认 → 飞影生成 → 轮询下载。"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.api import digital_human_service as service_mod
from server.infra.config import AppConfig


class FakeFish:
    def __init__(self, api_key, proxy="", **kwargs):
        self.api_key = api_key

    def list_voices(self):
        return [SimpleNamespace(to_dict=lambda: {
            "id": "voice-1", "title": "温柔女声", "state": "trained",
            "languages": ["zh"], "samples": ["https://cdn/sample.mp3"],
            "sample_url": "https://cdn/sample.mp3", "created_at": "2026-11-01",
        })]

    def fetch_sample(self, url):
        return b"sample"

    def synthesize(self, text, voice_id, **kwargs):
        return b"mp3-bytes"


class FakeHiFly:
    def __init__(self, api_key="", **kwargs):
        self.api_key = api_key

    def list_own_avatars(self):
        return [SimpleNamespace(to_dict=lambda: {
            "avatar": "av-1", "title": "示例老师乙测试", "kind": 1})]

    def upload_file(self, path):
        return "file-1"

    def create_by_audio(self, file_id, avatar, title, aigc_flag=0):
        return "task-1"

    def create_by_tts(self, text, avatar, voice, title, aigc_flag=0, st_show=0):
        return "task-2"

    def get_task(self, task_id):
        return SimpleNamespace(status=3, video_url="https://cdn/v.mp4",
                               duration=12, message="")

    def download_video(self, url, target):
        Path(target).write_bytes(b"video")
        return Path(target)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(service_mod.fish_mod, "FishClient", FakeFish)
    monkeypatch.setattr(service_mod.hifly_mod, "HiFlyClient", FakeHiFly)
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output",
                       hifly_api_key="hifly-key", fish_api_key="fish-key")
    app = create_app(config)
    app.state.digital_human._probe = lambda path: SimpleNamespace(duration_sec=10.0)
    return TestClient(app)


def test_flow_and_files(client, tmp_path):
    avatars = client.get("/api/digital-human/avatars").json()["items"]
    assert avatars == [{"avatar": "av-1", "title": "示例老师乙测试", "kind": 1}]
    voices = client.get("/api/digital-human/fish/voices").json()
    assert voices["voices"][0]["id"] == "voice-1"
    assert client.get("/api/digital-human/fish/voices/voice-1/sample").content == b"sample"

    task = client.post("/api/digital-human/tasks", json={
        "title": "测试成片", "mode": "text", "avatar_id": "av-1",
        "avatar_title": "示例老师乙测试", "voice_source": "fish",
        "fish_voice_id": "voice-1", "fish_voice_title": "温柔女声",
        "text": "这是一段测试文案。",
    }).json()
    task_id = task["id"]
    assert task["status"] == "draft"

    audio = client.post(f"/api/digital-human/tasks/{task_id}/audio",
                        json={"speed": 1.0, "volume": 0}).json()
    assert audio["audio_status"] == "ready"
    assert audio["audio_duration_sec"] == 10.0
    assert client.get(f"/api/digital-human/tasks/{task_id}/audio").content == b"mp3-bytes"

    approved = client.post(f"/api/digital-human/tasks/{task_id}/audio/approve").json()
    assert approved["audio_status"] == "approved"

    generating = client.post(f"/api/digital-human/tasks/{task_id}/generate").json()
    assert generating["status"] == "generating"
    assert generating["hifly_task_id"] == "task-1"

    done = client.post(f"/api/digital-human/tasks/{task_id}/poll").json()
    assert done["status"] == "ready"
    assert client.get(f"/api/digital-human/tasks/{task_id}/video").content == b"video"


def test_audio_must_be_confirmed(client):
    task = client.post("/api/digital-human/tasks", json={
        "voice_source": "fish", "fish_voice_id": "voice-1",
        "text": "文案", "avatar_id": "av-1",
    }).json()
    res = client.post(f"/api/digital-human/tasks/{task['id']}/generate")
    assert res.status_code == 400
    assert "音频" in res.json()["detail"]


def test_rename_duplicate_and_import(client):
    task = client.post("/api/digital-human/tasks", json={
        "title": "旧名字", "voice_source": "fish", "fish_voice_id": "voice-1",
        "text": "文案", "avatar_id": "av-1",
    }).json()
    renamed = client.patch(f"/api/digital-human/tasks/{task['id']}",
                           json={"title": "新名字"})
    assert renamed.json()["title"] == "新名字"
    copy = client.post(f"/api/digital-human/tasks/{task['id']}/duplicate").json()
    assert copy["id"] != task["id"]
    assert copy["text"] == "文案"
    assert copy["audio_status"] == "none"
    imported = client.post(
        "/api/digital-human/import-video",
        files={"file": ("已有数字人.mp4", b"video-bytes", "video/mp4")},
        data={"title": "导入测试"})
    assert imported.status_code == 200
    assert imported.json()["mode"] == "import"
    assert imported.json()["status"] == "ready"


def test_hifly_voice_text_path(client):
    task = client.post("/api/digital-human/tasks", json={
        "voice_source": "hifly", "hifly_voice_id": "hv-1",
        "text": "文案", "avatar_id": "av-1",
    }).json()
    res = client.post(f"/api/digital-human/tasks/{task['id']}/generate")
    assert res.status_code == 200
    assert res.json()["hifly_task_id"] == "task-2"


def test_生成任务可以排队_前一条完成后自动开始下一条(client):
    def make(title):
        return client.post("/api/digital-human/tasks", json={
            "title": title, "voice_source": "hifly", "hifly_voice_id": "hv-1",
            "text": "文案", "avatar_id": "av-1",
        }).json()

    first = make("第一条")
    second = make("第二条")
    started = client.post(f"/api/digital-human/tasks/{first['id']}/generate").json()
    assert started["status"] == "generating"
    queued = client.post(f"/api/digital-human/tasks/{second['id']}/generate").json()
    assert queued["status"] == "queued"
    assert queued["queue_position"] == 1

    done = client.post(f"/api/digital-human/tasks/{first['id']}/poll").json()
    assert done["status"] == "ready"
    next_task = client.get(f"/api/digital-human/tasks/{second['id']}").json()
    assert next_task["status"] == "generating"
    assert next_task["hifly_task_id"] == "task-2"


def _audio_task(client) -> dict:
    return client.post("/api/digital-human/tasks", json={
        "title": "音频驱动", "mode": "audio", "avatar_id": "av-1",
        "avatar_title": "示例老师乙测试"}).json()


class TestAudioUpload:
    """音频驱动：上传 mp3/m4a/wav（5–120 秒），再 approve→generate 走 create_by_audio。"""

    def test_上传后走create_by_audio(self, client):
        task = _audio_task(client)

        res = client.post(f"/api/digital-human/tasks/{task['id']}/audio/upload",
                          files={"file": ("驱动.mp3", b"mp3-bytes", "audio/mpeg")})
        assert res.status_code == 200
        body = res.json()
        assert body["audio_status"] == "ready"
        assert body["audio_duration_sec"] == 10.0
        assert client.get(f"/api/digital-human/tasks/{task['id']}/audio").content == b"mp3-bytes"

        client.post(f"/api/digital-human/tasks/{task['id']}/audio/approve")
        generating = client.post(f"/api/digital-human/tasks/{task['id']}/generate").json()
        assert generating["status"] == "generating"
        assert generating["hifly_task_id"] == "task-1"   # task-1 = create_by_audio

    def test_wav上传能正常播放(self, client):
        task = _audio_task(client)

        res = client.post(f"/api/digital-human/tasks/{task['id']}/audio/upload",
                          files={"file": ("采访.wav", b"wav-bytes", "audio/wav")})

        assert res.status_code == 200
        assert res.json()["audio_path"].endswith("audio.wav")
        audio = client.get(f"/api/digital-human/tasks/{task['id']}/audio")
        assert audio.headers["content-type"].startswith("audio/")

    def test_非法格式给400(self, client):
        task = _audio_task(client)

        res = client.post(f"/api/digital-human/tasks/{task['id']}/audio/upload",
                          files={"file": ("a.aac", b"aac", "audio/aac")})

        assert res.status_code == 400
        assert "mp3 / m4a / wav" in res.json()["detail"]

    def test_超120秒给400(self, client):
        task = _audio_task(client)
        client.app.state.digital_human._probe = (
            lambda path: SimpleNamespace(duration_sec=120.5))

        res = client.post(f"/api/digital-human/tasks/{task['id']}/audio/upload",
                          files={"file": ("长音频.mp3", b"mp3", "audio/mpeg")})

        assert res.status_code == 400
        assert "必须在" in res.json()["detail"]

    def test_文本驱动任务拒绝上传(self, client):
        task = client.post("/api/digital-human/tasks", json={
            "title": "文本", "mode": "text", "avatar_id": "av-1",
            "voice_source": "hifly", "hifly_voice_id": "hv-1", "text": "文案"}).json()

        res = client.post(f"/api/digital-human/tasks/{task['id']}/audio/upload",
                          files={"file": ("a.mp3", b"mp3", "audio/mpeg")})

        assert res.status_code == 400
        assert "音频驱动" in res.json()["detail"]
