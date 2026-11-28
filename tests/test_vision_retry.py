"""多 key 轮换 + 超时重试的单元测试（不连真网关）。"""

import json
import urllib.error

import pytest

from server.infra import llm_presets
from server.infra.settings import LocalSettings
from server.infra.video import vision


@pytest.fixture(autouse=True)
def reset_vision():
    vision.reset_provider()
    yield
    vision.reset_provider()


def test_多把key按顺序轮换():
    vision.configure_provider("qwen", "k1", keys=["k1", "k2", "k3"])

    assert vision.current_api_keys() == ["k1", "k2", "k3"]
    assert vision._key_candidates("k1") == ["k1", "k2", "k3"]
    assert vision._key_candidates("k1") == ["k2", "k3", "k1"]
    assert vision._key_candidates("k1") == ["k3", "k1", "k2"]


def test_显式外部key不参与池轮换():
    vision.configure_provider("qwen", "k1", keys=["k1", "k2"])

    assert vision._key_candidates("临时key") == ["临时key"]


def test_退避指数增长且有抖动(monkeypatch):
    monkeypatch.setattr(vision.random, "uniform", lambda low, high: 0.0)

    assert vision._retry_delay(0) == pytest.approx(1.0)
    assert vision._retry_delay(1) == pytest.approx(2.0)
    assert vision._retry_delay(2) == pytest.approx(4.0)
    assert vision._retry_delay(10) == pytest.approx(vision.RETRY_MAX_SEC)


def test_退避不会低于retry_after():
    assert vision._retry_delay(0, retry_after="7") >= 7.0


def test_超时时换key重试(monkeypatch):
    seen: list[str] = []
    sleeps: list[float] = []

    def fake_urlopen(request, timeout=0):
        seen.append(request.get_header("Authorization"))
        raise TimeoutError("网关超时")

    monkeypatch.setattr(vision, "open_url", fake_urlopen)
    monkeypatch.setattr(vision.time, "sleep", sleeps.append)
    vision.configure_provider("qwen", "k1", keys=["k1", "k2", "k3"])

    with pytest.raises(vision.VisionUnavailable):
        vision.post({"model": "qwen3.8-flash"}, "k1", attempts=3)

    assert seen == ["Bearer k1", "Bearer k2", "Bearer k3"]
    assert len(sleeps) == 2
    assert sleeps[0] < sleeps[1]


def test_429后换key成功(monkeypatch):
    calls = {"count": 0}
    sleeps: list[float] = []

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    def fake_urlopen(request, timeout=0):
        calls["count"] += 1
        if calls["count"] == 1:
            headers = {"Retry-After": "1"}
            raise urllib.error.HTTPError(request.full_url, 429, "too many", headers, None)
        return FakeResponse()

    monkeypatch.setattr(vision, "open_url", fake_urlopen)
    monkeypatch.setattr(vision.time, "sleep", sleeps.append)
    monkeypatch.setattr(vision.random, "uniform", lambda low, high: 0.0)
    vision.configure_provider("qwen", "k1", keys=["k1", "k2"])

    body = vision.post({"model": "qwen3.8-flash"}, "k1", attempts=3)

    assert body["choices"][0]["message"]["content"] == "ok"
    assert calls["count"] == 2
    assert sleeps and sleeps[0] >= 1.0


def test_设置里可以存多把key(tmp_path):
    settings = LocalSettings(tmp_path / "settings.json")
    settings.set_llm_key("qwen", "k1, k2\nk3")

    assert settings.llm_key("qwen") == "k1"
    assert settings.llm_keys("qwen") == ["k1", "k2", "k3"]
    settings.set_llm_key("qwen", "k9")
    assert settings.llm_key("qwen") == "k9"
    assert settings.llm_keys("qwen") == ["k9", "k2", "k3"], "只改主 key 不应丢掉备用 key"
    settings.set_llm_key("qwen", "")
    assert settings.llm_keys("qwen") == []


def test_环境变量多key优先(monkeypatch):
    preset = llm_presets.preset_of("qwen")
    monkeypatch.setenv("LLM_API_KEYS", "e1,e2")
    assert llm_presets.env_keys(preset) == ["e1", "e2"]
    assert llm_presets.resolved_key(preset, "stored") == "e1"
