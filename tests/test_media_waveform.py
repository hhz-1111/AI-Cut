"""音频波形接口：纯函数分桶 + 真 ffmpeg 解码（合成正弦，不依赖工程素材）。"""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig
from server.infra.media import find_ffmpeg, peak_buckets, waveform_of
from server.infra.media import waveform as waveform_module

SOURCE_NAME = "sine.mp4"


class TestPeakBuckets:
    def test_每桶取最小最大并归一化(self):
        pcm = np.array([0, 100, -200, 30000, -30000, 50], dtype=np.int16)

        peaks = peak_buckets(pcm, 3)

        assert len(peaks) == 3
        assert peaks[0] == pytest.approx([0.0, 100 / 32768], abs=1e-6)
        assert peaks[1] == pytest.approx([-200 / 32768, 30000 / 32768], abs=1e-6)
        assert peaks[2] == pytest.approx([-30000 / 32768, 50 / 32768], abs=1e-6)
        assert all(low <= high for low, high in peaks)

    def test_桶数就是请求的桶数(self):
        assert len(peak_buckets(np.zeros(1000, dtype=np.int16), 200)) == 200

    def test_极值不超出_minus1_到_1(self):
        pcm = np.array([-32768, 32767, 0, 1, -1], dtype=np.int16)

        peaks = peak_buckets(pcm, 2000)

        assert all(-1.0 <= low <= high <= 1.0 for low, high in peaks)
        assert min(low for low, _ in peaks) == pytest.approx(-1.0)
        assert max(high for _, high in peaks) == pytest.approx(32767 / 32768)

    def test_全零音频是一条平线(self):
        peaks = peak_buckets(np.zeros(500, dtype=np.int16), 200)

        assert peaks == [[0.0, 0.0]] * 200

    def test_比桶还短的音频不崩(self):
        peaks = peak_buckets(np.array([100], dtype=np.int16), 200)

        assert len(peaks) == 200
        json.dumps(peaks)  # 必须能直接进 JSON

    def test_空音频不崩(self):
        peaks = peak_buckets(np.array([], dtype=np.int16), 200)

        assert peaks == [[0.0, 0.0]] * 200


class TestWaveformOf:
    @pytest.mark.render
    def test_合成_wav_解出波形并落缓存(self, tmp_path):
        wav = _sine_wav(tmp_path / "sine.wav")

        result = waveform_of(tmp_path, wav, "sine", 400)

        assert result["bins"] == 400
        assert len(result["peaks"]) == 400
        assert max(high for _, high in result["peaks"]) > 0.1
        assert result["duration_sec"] == pytest.approx(1.0, abs=0.01)
        assert len(list((tmp_path / "waveforms").glob("*.json"))) == 1

    @pytest.mark.render
    def test_命中缓存不再解码(self, tmp_path, monkeypatch):
        wav = _sine_wav(tmp_path / "sine.wav")
        first = waveform_of(tmp_path, wav, "sine", 400)

        def _boom(source):
            raise AssertionError("命中缓存时不该再解码")

        monkeypatch.setattr(waveform_module, "decode_pcm", _boom)

        assert waveform_of(tmp_path, wav, "sine", 400) == first

    @pytest.mark.render
    def test_没音轨的文件给中文错误(self, tmp_path, encoder):
        clip = tmp_path / "无声.mp4"
        _run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=240x320:d=1:r=30",
                     *encoder.args, str(clip)])

        with pytest.raises(RuntimeError, match="没有音轨|损坏"):
            waveform_of(tmp_path, clip, "无声", 200)


@pytest.fixture()
def app(tmp_path):
    return create_app(AppConfig(
        projects_dir=tmp_path / "projects", library_dir=tmp_path / "library",
        output_dir=tmp_path / "output"))


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


class TestWaveformEndpoint:
    def test_找不到的素材给_404(self, client):
        assert client.get("/api/media/没有/waveform").status_code == 404

    def test_bins_超出范围给_422(self, client):
        assert client.get("/api/media/没有/waveform",
                          params={"bins": 199}).status_code == 422
        assert client.get("/api/media/没有/waveform",
                          params={"bins": 20001}).status_code == 422

    @pytest.mark.render
    def test_接口返回波形并缓存(self, app, client, encoder):
        _make_sine_video(app.state.config.library_dir, encoder)

        response = client.get("/api/media/sine/waveform", params={"bins": 400})

        assert response.status_code == 200
        body = response.json()
        assert body["bins"] == 400
        assert len(body["peaks"]) == 400
        assert max(high for _, high in body["peaks"]) > 0.1
        assert body["duration_sec"] == pytest.approx(1.0, abs=0.05)
        cache = list((app.state.config.workspace_dir / "waveforms").glob("*.json"))
        assert len(cache) == 1
        assert client.get("/api/media/sine/waveform",
                          params={"bins": 400}).json() == body


def _run_ffmpeg(args: list[str]) -> None:
    command = [str(find_ffmpeg()), "-v", "error", "-y", *args]
    try:
        subprocess.run(command, check=True, capture_output=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        pytest.skip(f"本机造不出测试音频，跳过：{exc}")


def _sine_wav(target: Path) -> Path:
    _run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(target)])
    return target


def _make_sine_video(folder: Path, encoder) -> Path:
    """画面只为让素材过得了 media_index 的"必须是视频"这一关，波形只认音轨。"""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / SOURCE_NAME
    _run_ffmpeg(["-f", "lavfi", "-i", "color=c=black:s=240x320:d=1:r=30",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                 "-shortest", *encoder.args, "-c:a", "aac", "-b:a", "64k",
                 str(target)])
    return target
