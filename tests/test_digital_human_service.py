"""数字人「音频驱动」上传：时长/格式/大小校验、清 breath、走 create_by_audio。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from server.api import digital_human_inputs as inputs_mod
from server.api import digital_human_service as service_mod
from server.api.digital_human_service import (
    MAX_AUDIO_SEC,
    MIN_AUDIO_SEC,
    DigitalHumanError,
    DigitalHumanService,
)
from server.infra.media.probe import ProbeError


class FakeProbe:
    def __init__(self, duration: float = 10.0) -> None:
        self.duration = duration

    def __call__(self, path):
        if not Path(path).is_file():
            raise ProbeError("文件不存在")
        return SimpleNamespace(duration_sec=self.duration)


class FakeHiFly:
    calls: list[tuple] = []

    def __init__(self, api_key="", **kwargs) -> None:
        self.api_key = api_key

    def upload_file(self, path):
        FakeHiFly.calls.append(("upload_file", Path(path).name))
        return "file-1"

    def create_by_audio(self, file_id, avatar, title, aigc_flag=0):
        FakeHiFly.calls.append(("create_by_audio", file_id, avatar))
        return "task-audio"

    def create_by_tts(self, *args, **kwargs):
        FakeHiFly.calls.append(("create_by_tts",))
        return "task-tts"


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(service_mod.hifly_mod, "HiFlyClient", FakeHiFly)
    FakeHiFly.calls.clear()
    handler = DigitalHumanService(
        tmp_path / "dh", lambda: SimpleNamespace(hifly_api_key="k"),
        probe_media=FakeProbe())
    return handler


def _audio_task(service, **fields) -> dict:
    return service.create_task("音频驱动", "audio", avatar_id="av-1",
                               avatar_title="示例老师乙测试", **fields)


def _upload(service, task_id, filename="a.mp3", data=b"audio-bytes", duration=10.0):
    service._probe.duration = duration
    return service.upload_audio(task_id, data, filename)


class TestUpload:
    def test_上传成功_记录路径时长并清breath(self, service):
        task = _audio_task(service)
        service.store.update(task["id"], breath_status="ready",
                             audio_original_path="/tmp/orig.mp3",
                             breath_cut_count=3)

        updated = _upload(service, task["id"], "采访.wav", b"wav-bytes", 33.5)

        assert updated["audio_status"] == "ready"
        assert updated["audio_duration_sec"] == 33.5
        assert updated["audio_path"].endswith("audio.wav")
        assert Path(updated["audio_path"]).read_bytes() == b"wav-bytes"
        assert updated["breath_status"] == "none"
        assert updated["audio_original_path"] == ""
        assert updated["breath_cut_count"] == 0

    @pytest.mark.parametrize("duration", [MIN_AUDIO_SEC, MAX_AUDIO_SEC])
    def test_时长边界内接受(self, service, duration):
        task = _audio_task(service)

        updated = _upload(service, task["id"], duration=duration)

        assert updated["audio_duration_sec"] == duration

    @pytest.mark.parametrize("duration", [MIN_AUDIO_SEC - 0.1, MAX_AUDIO_SEC + 0.1])
    def test_时长超限拒绝并删文件(self, service, duration):
        task = _audio_task(service)

        with pytest.raises(DigitalHumanError) as err:
            _upload(service, task["id"], duration=duration)

        assert "必须在" in str(err.value)
        assert not (service.task_dir(task["id"]) / "audio.mp3").exists()
        assert service.store.get(task["id"])["audio_status"] == "none"

    @pytest.mark.parametrize("name", ["a.aac", "a.txt", "没有后缀", "a.mp4"])
    def test_非法格式拒绝(self, service, name):
        task = _audio_task(service)

        with pytest.raises(DigitalHumanError) as err:
            _upload(service, task["id"], filename=name)

        assert "mp3 / m4a / wav" in str(err.value)
        assert list(service.task_dir(task["id"]).glob("audio.*")) == []

    def test_空文件拒绝(self, service):
        task = _audio_task(service)

        with pytest.raises(DigitalHumanError) as err:
            _upload(service, task["id"], data=b"")

        assert "空" in str(err.value)

    def test_超过100MB拒绝(self, service, monkeypatch):
        monkeypatch.setattr(inputs_mod, "MAX_AUDIO_BYTES", 10)
        task = _audio_task(service)

        with pytest.raises(DigitalHumanError) as err:
            _upload(service, task["id"], data=b"x" * 11)

        assert "100MB" in str(err.value)

    def test_只允许音频驱动任务(self, service):
        text_task = service.create_task("文本", "text", avatar_id="av-1")

        with pytest.raises(DigitalHumanError) as err:
            _upload(service, text_task["id"])

        assert "音频驱动" in str(err.value)

    @pytest.mark.parametrize("status", ["generating", "queued", "ready"])
    def test_只允许草稿或失败任务(self, service, status):
        task = _audio_task(service)
        service.store.update(task["id"], status=status)

        with pytest.raises(DigitalHumanError) as err:
            _upload(service, task["id"])

        assert "不能再换音频" in str(err.value)

    def test_失败任务可以重新上传(self, service):
        task = _audio_task(service)
        service.store.update(task["id"], status="failed")

        updated = _upload(service, task["id"])

        assert updated["audio_status"] == "ready"


class TestCreateByAudio:
    def test_上传后approve_generate走create_by_audio(self, service):
        task = _audio_task(service)
        _upload(service, task["id"], "驱动.m4a", b"m4a-bytes")

        approved = service.approve_audio(task["id"])
        assert approved["audio_status"] == "approved"

        generating = service.generate_video(task["id"])

        assert generating["status"] == "generating"
        assert generating["hifly_task_id"] == "task-audio"
        assert ("upload_file", "audio.m4a") in FakeHiFly.calls
        assert ("create_by_audio", "file-1", "av-1") in FakeHiFly.calls
        assert not any(call[0] == "create_by_tts" for call in FakeHiFly.calls)
