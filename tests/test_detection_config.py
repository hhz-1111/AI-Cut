"""检测阈值配置：app.json 的 detection 段 → AppConfig.detection。

用户抱怨过"阈值全硬编码、很僵硬"；这里钉死：默认值齐全、可以逐项覆盖、
写错键名/类型要当场报人话、整段能直接构造 DetectionConfig。
"""

import json

import pytest

from server.domain.video.brolls import DetectionConfig
from server.infra.config import AppConfig
from server.infra.config_defaults import DEFAULT_DETECTION


def write_config(root, values: dict) -> None:
    folder = root / "config"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "app.json").write_text(json.dumps(values), encoding="utf-8")


def test_默认detection段齐全(tmp_path):
    config = AppConfig.load(root=tmp_path, env={})

    assert config.detection == DEFAULT_DETECTION


def test_整段能直接构造DetectionConfig(tmp_path):
    """matching_pipeline 会把这一整段传进 DetectionConfig（matching-dev 接线）。"""
    config = AppConfig.load(root=tmp_path, env={})

    settings = DetectionConfig(**config.detection)

    assert settings.max_broll_sec == 4.0
    assert settings.high == 0.65
    assert settings.boundary_radius_frames == 3


def test_配置文件逐项覆盖(tmp_path):
    write_config(tmp_path, {"detection": {"max_broll_sec": 3.0, "high": 0.7}})

    config = AppConfig.load(root=tmp_path, env={})

    assert config.detection["max_broll_sec"] == 3.0
    assert config.detection["high"] == 0.7
    assert config.detection["low"] == DEFAULT_DETECTION["low"], "没写的键要保留默认"


def test_帧数类配置落成int(tmp_path):
    """JSON 里写成 15.0 也能收，但传给 len/切片的地方要的是 int。"""
    write_config(tmp_path, {"detection": {"min_shot_frames": 15.0}})

    config = AppConfig.load(root=tmp_path, env={})

    assert config.detection["min_shot_frames"] == 15
    assert isinstance(config.detection["min_shot_frames"], int)


def test_键名写错要报清楚是哪个字段(tmp_path):
    write_config(tmp_path, {"detection": {"cut_thresold": 30}})

    with pytest.raises(ValueError, match="cut_thresold"):
        AppConfig.load(root=tmp_path, env={})


def test_值不是数字要报清楚是哪个字段(tmp_path):
    write_config(tmp_path, {"detection": {"high": "0.7"}})

    with pytest.raises(ValueError, match="detection.high"):
        AppConfig.load(root=tmp_path, env={})
