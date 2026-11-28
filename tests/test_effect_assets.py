"""仓库自带素材包：目标机器不装剪映、不重跑导入也能加载三组序列帧。

`assets/anim_effects` 是 `scripts/anim/bundle_effect_assets.py --write` 的产物，
随仓库进 git；workspace 里从剪映导入的那份只用于更新素材。
"""

from pathlib import Path

import pytest

from server.infra.render.effect_assets import EffectAssets
from server.infra.render.effect_params import load_effect_catalog

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED = REPO_ROOT / "assets" / "anim_effects"
EFFECTS = REPO_ROOT / "config" / "text_effects.json"

#: 尺寸写死：包打错了（截帧、换包）这里要炸，不能悄悄放过去。
FRAME_SIZE = {"gold_mask": (128, 72), "gold": (512, 512), "snow": (960, 384)}


@pytest.fixture(scope="module")
def sequences():
    catalog = load_effect_catalog(EFFECTS)
    refs = {ref.name: ref for preset in catalog.presets.values()
            for ref in preset.sequences.values()}
    assert set(refs) == set(FRAME_SIZE)  # 配置里少一组，说明素材包没人用了
    return refs


def test_workspace_空的时候_自带包能加载三组序列(tmp_path, sequences):
    for name, ref in sequences.items():
        # 每组单独建实例：金粉一组解码后就有近 900MB，三组同时驻留没必要
        assets = EffectAssets(tmp_path / "空的workspace", BUNDLED)
        frames = assets.sequence(ref)
        assert frames is not None, f"自带包没读出 {name}"
        assert len(frames) == ref.frames
        height, width = frames[0].shape[:2]
        assert (width, height) == FRAME_SIZE[name]


def test_两个来源都空时报缺素材(tmp_path):
    catalog = load_effect_catalog(EFFECTS)
    assets = EffectAssets(tmp_path / "workspace", tmp_path / "bundled")
    for effect_id in catalog.ids():
        preset = catalog.get(effect_id)
        assert assets.missing(preset)
        assert assets.sequence(next(iter(preset.sequences.values()))) is None
