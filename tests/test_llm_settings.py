"""模型服务设置：qwen 默认 / 小米 MiMo 保留。

契约见 `.scratch/coordination/llm-settings-contract.md`：字段名/URL/返回结构不许改。
这里盯四件事：
  · 本机设置存 provider + 两把 key，接口只回尾号；
  · 环境变量优先；
  · 切 provider 立刻生效（检测重建，缓存 key 跟着模型变）。
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.api import detection_cache, match_cache_key
from server.api import create_app
from server.infra import llm_presets
from server.infra.config import AppConfig
from server.infra.settings import LocalSettings
from server.infra.video import classify as classify_module
from server.infra.video import script_reader, vision

QWEN = "qwen"
MIMO = "mimo"
ENV_NAMES = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
             "MIMO_API_KEY", "MIMO_BASE_URL", "MIMO_MODEL",
             "MIMO_CLASSIFY_WIDTH", "MIMO_OCR_FRAME_WIDTH")


@pytest.fixture(autouse=True)
def clean_llm_state(monkeypatch):
    """环境变量清干净 + 视觉模块回到"未装配"，别让进程内状态污染别的测试。"""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    vision.reset_provider()
    yield
    vision.reset_provider()


def make_client(tmp_path: Path):
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    app = create_app(config)
    return TestClient(app), app


def settings_file(tmp_path: Path) -> Path:
    return tmp_path / "settings.json"


def provider_of(body: dict, provider_id: str) -> dict:
    return next(item for item in body["providers"] if item["id"] == provider_id)


def put_active(client, provider: str):
    return client.put("/api/settings/llm/active", json={"provider": provider})


def put_key(client, provider: str, key: str):
    return client.put(f"/api/settings/llm/{provider}/key", json={"key": key})


class TestPresets:
    def test_默认是通义千问(self):
        preset = llm_presets.preset_of(QWEN)

        assert preset.label == "通义千问"
        assert preset.model == "qwen3.8-flash"
        assert preset.base_url == "https://llm.gw.dachensky.com/v1/chat/completions"
        assert preset.extra_body == {"enable_thinking": False}

    def test_小米_MiMo_预设保留(self):
        preset = llm_presets.preset_of(MIMO)

        assert preset.model == "mimo-v2.6-pro"
        assert preset.base_url == "https://api.xiaomimimo.com/v1/chat/completions"
        assert preset.extra_body == {}

    def test_不认识的_provider_报错(self):
        with pytest.raises(ValueError):
            llm_presets.preset_of("openai")


class TestStorage:
    def test_没存过就是_qwen(self, tmp_path):
        settings = LocalSettings(settings_file(tmp_path))

        assert settings.llm_provider() == QWEN

    def test_provider_和两把_key_分开存(self, tmp_path):
        settings = LocalSettings(settings_file(tmp_path))
        settings.set_llm_provider(MIMO)
        settings.set_llm_key(QWEN, "sk-qwen-1111")
        settings.set_llm_key(MIMO, "sk-mimo-2222")

        reloaded = LocalSettings(settings_file(tmp_path))

        assert reloaded.llm_provider() == MIMO
        assert reloaded.llm_key(QWEN) == "sk-qwen-1111"
        assert reloaded.llm_key(MIMO) == "sk-mimo-2222"
        stored = json.loads(settings_file(tmp_path).read_text(encoding="utf-8"))
        assert stored["llm_provider"] == MIMO
        assert stored["llm_key_qwen"] == "sk-qwen-1111"

    def test_空字符串清掉_key(self, tmp_path):
        settings = LocalSettings(settings_file(tmp_path))
        settings.set_llm_key(QWEN, "sk-qwen-1111")
        settings.set_llm_key(QWEN, "")

        assert settings.llm_key(QWEN) == ""
        stored = json.loads(settings_file(tmp_path).read_text(encoding="utf-8"))
        assert "llm_key_qwen" not in stored

    def test_老设置只有_vision_key_时按_mimo_迁移(self, tmp_path):
        """升级前那把 vision_api_key 历史上就是 MiMo 的 key，不能拿去打 qwen 网关。"""
        settings_file(tmp_path).write_text(
            json.dumps({"vision_api_key": "sk-old-mimo-9999"}), encoding="utf-8")
        settings = LocalSettings(settings_file(tmp_path))

        assert settings.llm_provider() == MIMO
        assert settings.llm_key(MIMO) == "sk-old-mimo-9999"
        assert settings.llm_key(QWEN) == ""


class TestGetSettings:
    def test_默认_qwen_两家都列出来(self, tmp_path):
        client, _app = make_client(tmp_path)

        body = client.get("/api/settings/llm").json()

        assert body["active"] == QWEN
        assert [item["id"] for item in body["providers"]] == [QWEN, MIMO]
        qwen = provider_of(body, QWEN)
        assert set(qwen) == {"id", "label", "model", "base_url",
                             "configured", "hint", "from_env"}
        assert qwen["configured"] is False and qwen["hint"] == ""
        assert provider_of(body, MIMO)["configured"] is False

    def test_key_只回尾号_不回明文(self, tmp_path):
        client, _app = make_client(tmp_path)

        response = put_key(client, QWEN, "sk-very-secret-abcd")

        assert response.status_code == 200, response.text
        assert response.json()["configured"] is True
        assert response.json()["hint"] == "尾号 abcd"
        raw = client.get("/api/settings/llm").text
        assert "sk-very-secret-abcd" not in raw
        assert "尾号 abcd" in raw

    def test_多把_key_只回主key尾号并给数量(self, tmp_path):
        client, _app = make_client(tmp_path)

        response = put_key(client, QWEN, "sk-one-aaaa\nsk-two-bbbb\nsk-three-cccc")

        assert response.status_code == 200, response.text
        assert response.json()["hint"] == "尾号 aaaa · 共 3 把"
        raw = client.get("/api/settings/llm").text
        assert "sk-one-aaaa" not in raw and "sk-two-bbbb" not in raw

    def test_清空_key(self, tmp_path):
        client, _app = make_client(tmp_path)
        put_key(client, QWEN, "sk-very-secret-abcd")

        response = put_key(client, QWEN, "")

        assert response.json()["configured"] is False
        assert client.get("/api/settings/llm").json()["providers"][0]["hint"] == ""

    def test_不认识的_provider_给_404(self, tmp_path):
        client, _app = make_client(tmp_path)

        assert put_key(client, "openai", "x").status_code == 404

    def test_active_非法值给_422(self, tmp_path):
        client, _app = make_client(tmp_path)

        assert put_active(client, "openai").status_code == 422


class TestSwitchProvider:
    def test_切换立刻生效并持久化(self, tmp_path):
        client, app = make_client(tmp_path)
        put_key(client, QWEN, "sk-qwen-qwer")
        put_key(client, MIMO, "sk-mimo-asdf")

        body = put_active(client, MIMO).json()

        assert body["active"] == MIMO
        assert client.get("/api/settings/llm").json()["active"] == MIMO
        assert json.loads(settings_file(tmp_path).read_text(encoding="utf-8"))[
            "llm_provider"] == MIMO
        # 视觉模块和分类器都切过去了
        assert vision.current_provider() == MIMO
        assert vision.current_model() == "mimo-v2.6-pro"
        assert app.state.shot_classifier.model == "mimo-v2.6-pro"
        assert app.state.shot_classifier.model == vision.current_model()
        assert app.state.config.vision_api_key == "sk-mimo-asdf"

    def test_切回_qwen_模型和_key_都换回来(self, tmp_path):
        client, app = make_client(tmp_path)
        put_key(client, QWEN, "sk-qwen-qwer")
        put_key(client, MIMO, "sk-mimo-asdf")
        put_active(client, MIMO)

        put_active(client, QWEN)

        assert vision.current_model() == "qwen3.8-flash"
        assert app.state.shot_classifier.model == "qwen3.8-flash"
        assert app.state.config.vision_api_key == "sk-qwen-qwer"

    def test_给非当前_provider_存_key_不影响当前(self, tmp_path):
        client, app = make_client(tmp_path)
        put_key(client, QWEN, "sk-qwen-qwer")

        put_key(client, MIMO, "sk-mimo-asdf")

        assert vision.current_provider() == QWEN
        assert app.state.shot_classifier.model == "qwen3.8-flash"


class TestEnvPriority:
    def test_环境变量_key_优先且界面标出来(self, tmp_path, monkeypatch):
        client, _app = make_client(tmp_path)
        put_key(client, QWEN, "sk-stored-0000")
        monkeypatch.setenv("LLM_API_KEY", "sk-env-1111")
        put_active(client, QWEN)   # 重新 resolve 一次，让 config 同步

        qwen = provider_of(client.get("/api/settings/llm").json(), QWEN)

        assert qwen["from_env"] is True
        assert qwen["hint"] == "尾号 1111"
        assert vision.current_api_key() == "sk-env-1111"

    def test_切_provider_时_key_来源也跟着换(self, tmp_path, monkeypatch):
        client, _app = make_client(tmp_path)
        monkeypatch.setenv("LLM_API_KEY", "sk-env-qwen-1111")
        monkeypatch.setenv("MIMO_API_KEY", "sk-env-mimo-2222")

        body = put_active(client, MIMO).json()

        mimo = provider_of(body, MIMO)
        assert mimo["from_env"] is True and mimo["hint"] == "尾号 2222"
        assert vision.current_api_key() == "sk-env-mimo-2222"

    def test_环境变量模型名覆盖预设(self, tmp_path, monkeypatch):
        client, _app = make_client(tmp_path)
        put_key(client, QWEN, "sk-qwen-qwer")
        monkeypatch.setenv("LLM_MODEL", "qwen-test-x")

        qwen = provider_of(client.get("/api/settings/llm").json(), QWEN)

        assert qwen["model"] == "qwen-test-x"
        assert vision.current_model() == "qwen-test-x"


class TestLegacyEndpoints:
    def test_旧_vision_端点_读的就是当前_provider(self, tmp_path):
        client, _app = make_client(tmp_path)

        client.put("/api/settings/keys/vision", json={"key": "sk-first-1234"})
        status = client.get("/api/settings/vision").json()

        assert status["configured"] is True and status["hint"] == "尾号 1234"
        stored = json.loads(settings_file(tmp_path).read_text(encoding="utf-8"))
        assert stored["llm_key_qwen"] == "sk-first-1234"
        assert client.get("/api/settings/keys").json()["vision"] == status

    def test_旧_vision_端点_写当前_provider_的_key(self, tmp_path):
        client, _app = make_client(tmp_path)
        put_active(client, MIMO)

        client.put("/api/settings/vision", json={"key": "sk-mimo-5678"})

        stored = json.loads(settings_file(tmp_path).read_text(encoding="utf-8"))
        assert stored["llm_key_mimo"] == "sk-mimo-5678"
        assert client.get("/api/settings/vision").json()["hint"] == "尾号 5678"

    def test_老设置文件启动时按_mimo_继续跑(self, tmp_path):
        settings_file(tmp_path).write_text(
            json.dumps({"vision_api_key": "sk-old-mimo-9999"}), encoding="utf-8")
        client, app = make_client(tmp_path)

        body = client.get("/api/settings/llm").json()

        assert body["active"] == MIMO
        assert app.state.shot_classifier is not None


class TestEnvMigration:
    def test_老环境只设了_MIMO_KEY_时继续按_mimo_跑(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MIMO_API_KEY", "sk-env-mimo-2222")

        client, app = make_client(tmp_path)

        assert client.get("/api/settings/llm").json()["active"] == MIMO
        assert app.state.shot_classifier is not None

    def test_只设了_LLM_KEY_时还是_qwen(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LLM_API_KEY", "sk-env-qwen-1111")

        client, app = make_client(tmp_path)

        assert client.get("/api/settings/llm").json()["active"] == QWEN
        assert app.state.shot_classifier is not None


class TestFrameWidths:
    """压帧参数跟着 provider 走：qwen 省 token（360/320），mimo 保持原口径（0/480）。"""

    def test_qwen_默认压到_360_320(self):
        vision.configure_provider(QWEN, "sk-qwen-qwer")

        assert vision.classify_width() == 360
        assert vision.ocr_width() == 320

    def test_mimo_回原尺寸和_480(self):
        vision.configure_provider(MIMO, "sk-mimo-asdf")

        assert vision.classify_width() == 0
        assert vision.ocr_width() == 480

    def test_未装配时保持老默认(self):
        assert vision.classify_width() == 0
        assert vision.ocr_width() == 480

    def test_环境变量覆盖_dev(self, monkeypatch):
        monkeypatch.setenv("MIMO_CLASSIFY_WIDTH", "240")
        monkeypatch.setenv("MIMO_OCR_FRAME_WIDTH", "200")

        vision.configure_provider(QWEN, "sk-qwen-qwer")

        assert vision.classify_width() == 240
        assert vision.ocr_width() == 200

    def test_判类抽帧请求时才取宽度(self, monkeypatch):
        seen = {}

        def fake_extract(video, frame, width=0, fps=None):
            seen["width"] = width
            return b"frame"

        monkeypatch.setattr(classify_module, "extract_frame", fake_extract)
        vision.configure_provider(QWEN, "sk-qwen-qwer")

        classify_module.MiMoShotClassifier()._frames(
            "v.mp4", SimpleNamespace(start_frame=0, end_frame=30), 30)

        assert seen["width"] == 360

    def test_OCR抽帧请求时才取宽度(self, monkeypatch):
        seen = {}

        def fake_extract(video, frames, **kwargs):
            seen.update(kwargs)
            return [b"frame"] * len(frames)

        monkeypatch.setattr(script_reader, "extract_frames", fake_extract)
        vision.configure_provider(QWEN, "sk-qwen-qwer")

        script_reader._extract_all("v.mp4", [(0, 30, (1,))], 30)

        assert seen["width"] == 320


class TestCacheKeys:
    def test_检测缓存版本带当前模型(self, tmp_path):
        client, _app = make_client(tmp_path)
        put_key(client, QWEN, "sk-qwen-qwer")
        put_key(client, MIMO, "sk-mimo-asdf")

        assert detection_cache.versions()["model"] == "qwen3.8-flash"
        put_active(client, MIMO)
        assert detection_cache.versions()["model"] == "mimo-v2.6-pro"

    def test_计划_key_随模型失效(self, tmp_path, monkeypatch):
        monkeypatch.setattr(match_cache_key, "project_fingerprint", lambda project: "")
        monkeypatch.setattr(match_cache_key, "materials_fingerprint",
                            lambda profiles, project_id: "")
        ctx = {"digest": "d", "asset_id": "a", "profiles": {},
               "paths": {"pairs": tmp_path / "pairs.json"}}
        project = SimpleNamespace(id="p1")
        vision.configure_provider(QWEN, "sk-qwen-qwer")
        before = match_cache_key.plan_key(ctx, project)

        vision.configure_provider(MIMO, "sk-mimo-asdf")
        after = match_cache_key.plan_key(ctx, project)

        assert before != after

    def test_OCR缓存版本带模型和抽帧宽度(self, monkeypatch):
        vision.configure_provider(QWEN, "sk-qwen-qwer")
        first = script_reader.cache_version()

        assert "qwen3.8-flash" in first and first.endswith("|320")
        monkeypatch.setenv("MIMO_OCR_FRAME_WIDTH", "160")
        assert script_reader.cache_version().endswith("|160")
        assert script_reader.cache_version() != first
