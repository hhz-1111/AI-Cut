"""打包相关：编码器自动挑 + 设置页填 key 立刻生效。

这两条是"安装包发给别人"暴露出来的真问题：
  · 默认编码器写死 h264_nvenc，没显卡的机器要到点导出才失败；
  · key 只在服务启动时装配，填完不重启等于没填。
"""

from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig
from server.infra.media import BinaryNotFound
from server.infra.render import encoder as encoder_module


def _config(tmp_path, **overrides) -> AppConfig:
    return AppConfig(projects_dir=tmp_path / "projects",
                     library_dir=tmp_path / "library",
                     output_dir=tmp_path / "output",
                     **overrides)


def _patch_probe(monkeypatch, usable: bool) -> None:
    monkeypatch.delenv(encoder_module.ENV_ENCODER, raising=False)
    monkeypatch.setattr(encoder_module, "_works", lambda *_: usable)
    monkeypatch.setattr(encoder_module, "find_ffmpeg", lambda: "ffmpeg")


def test_环境变量指定编码器时优先(monkeypatch):
    monkeypatch.setenv(encoder_module.ENV_ENCODER, "libx264")
    monkeypatch.setattr(encoder_module, "_works", lambda *_: True)

    assert encoder_module.choose_encoder() == "libx264"


def test_没有可用_nvenc_退软件编码(monkeypatch):
    _patch_probe(monkeypatch, usable=False)

    assert encoder_module.choose_encoder() == encoder_module.SOFTWARE


def test_有可用_nvenc_用硬件编码(monkeypatch):
    _patch_probe(monkeypatch, usable=True)

    assert encoder_module.choose_encoder() == encoder_module.NVENC


def test_找不到_ffmpeg_不拦服务启动(monkeypatch):
    monkeypatch.delenv(encoder_module.ENV_ENCODER, raising=False)

    def missing():
        raise BinaryNotFound("没有 FFmpeg")

    monkeypatch.setattr(encoder_module, "find_ffmpeg", missing)

    assert encoder_module.choose_encoder() == encoder_module.SOFTWARE


def test_填完_key_不重启就有检测(tmp_path):
    app = create_app(_config(tmp_path))
    assert app.state.shot_classifier is None

    response = TestClient(app).put("/api/settings/vision", json={"key": "mimo-key"})

    assert response.status_code == 200, response.text
    assert response.json()["configured"] is True
    assert app.state.shot_classifier is not None


def test_清掉_key_检测一起撤掉(tmp_path):
    app = create_app(_config(tmp_path, vision_api_key="mimo-key"))
    assert app.state.shot_classifier is not None

    response = TestClient(app).put("/api/settings/vision", json={"key": ""})

    assert response.json()["configured"] is False
    assert app.state.shot_classifier is None
