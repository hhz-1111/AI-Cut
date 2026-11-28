"""配镜口径开关接线：config/app.json 的 match 段 → AppConfig.match → PrefilterConfig。

守四件事：
  · 默认 soft（3.4 新口径）；
  · app.json 配 hard 就是 hard（一键回滚）；
  · 环境变量 CUT_MATCH_SCOPE_MODE 覆盖配置文件（不进配置文件也能临时回 hard）；
  · 值写错回 soft（配置坏了别让应用起不来），键写错要报错（别静默忽略）。
"""

import json
from types import SimpleNamespace

import pytest

from server.api.matching_pipeline import _prefilter_config
from server.infra.config import AppConfig
from server.infra.config_defaults import ENV_MATCH_SCOPE_MODE, prefilter_config_of


def write_config(root, payload: dict) -> None:
    config_dir = root / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "app.json").write_text(json.dumps(payload, ensure_ascii=False),
                                         encoding="utf-8")


def test_默认是soft(tmp_path):
    config = AppConfig.load(root=tmp_path, env={})

    assert config.match == {"scope_mode": "soft"}
    assert prefilter_config_of(config.match).scope_mode == "soft"


def test_app_json里配hard就走hard(tmp_path):
    write_config(tmp_path, {"match": {"scope_mode": "hard"}})

    config = AppConfig.load(root=tmp_path, env={})

    assert config.match == {"scope_mode": "hard"}
    assert prefilter_config_of(config.match).scope_mode == "hard"


def test_环境变量覆盖配置文件也可以回hard(tmp_path):
    write_config(tmp_path, {"match": {"scope_mode": "hard"}})

    config = AppConfig.load(root=tmp_path, env={ENV_MATCH_SCOPE_MODE: "soft"})

    assert config.match == {"scope_mode": "soft"}


def test_值写错回soft_不炸启动(tmp_path):
    write_config(tmp_path, {"match": {"scope_mode": "半软"}})

    config = AppConfig.load(root=tmp_path, env={})

    assert config.match == {"scope_mode": "soft"}


def test_键写错要报错(tmp_path):
    write_config(tmp_path, {"match": {"scope": "hard"}})

    with pytest.raises(ValueError):
        AppConfig.load(root=tmp_path, env={})


def test_装配层拿得到开关_精简state回默认soft():
    hard_state = SimpleNamespace(config=SimpleNamespace(match={"scope_mode": "hard"}))
    assert _prefilter_config(hard_state).scope_mode == "hard"

    assert _prefilter_config(SimpleNamespace(config=SimpleNamespace())).scope_mode == "soft"
    assert _prefilter_config(SimpleNamespace()).scope_mode == "soft"
