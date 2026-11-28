"""整行特效参数表：读得进、曲线算得对、报错说人话。

参数表是 `scripts/anim/build_effect_config.py` 从剪映效果包生成的，这里不连剪映，
只验证"产品拿到的这张表"能按文档的公式算出该有的数。
"""

from pathlib import Path

import pytest

from server.infra.render.effect_params import (Curve, curve_value,
                                               load_effect_catalog)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / "config" / "text_effects.json"


@pytest.fixture(scope="module")
def catalog():
    return load_effect_catalog(CONFIG)


class TestCatalog:
    def test_两套特效都在(self, catalog):
        assert catalog.ids() == ["gold", "snow"]

    def test_金粉时长用包默认_两秒(self, catalog):
        gold = catalog.get("gold")
        assert float(gold.duration_sec) == 2.0
        assert float(gold.max_sec) == 2.0

    def test_冰雪时长_一点五秒(self, catalog):
        snow = catalog.get("snow")
        assert float(snow.duration_sec) == 1.5

    def test_序列名字和帧数(self, catalog):
        gold = catalog.get("gold")
        assert gold.sequences["mask"].name == "gold_mask"
        assert gold.sequences["mask"].frames == 181
        assert gold.sequences["mask"].last_index == 180
        assert gold.sequences["particles"].premultiplied is True

    def test_不认识的_id_报中文(self, catalog):
        with pytest.raises(ValueError) as error:
            catalog.get("nope")
        assert "不认识" in str(error.value)
        assert "gold" in str(error.value)


class TestCurves:
    def test_辉光半径曲线_段前恒定_段末归零(self, catalog):
        curve = catalog.get("gold").curves["PEDG_0001_0_0"]
        assert curve.value(0.0) == pytest.approx(174.0)
        assert curve.value(185.0) == pytest.approx(174.0)
        assert curve.value(230.0) == pytest.approx(0.0)
        assert 0.0 < curve.value(208.0) < 174.0

    def test_辉光强度曲线_从四到零(self, catalog):
        curve = catalog.get("gold").curves["PEDG_0002_0_1"]
        assert curve.value(0.0) == pytest.approx(4.0)
        assert curve.value(230.0) == pytest.approx(0.0)

    def test_冰雪_alpha_曲线从满值开始(self, catalog):
        curve = catalog.get("snow").curves["ADBE_Text_Percent_Start_0_0"]
        assert curve.value(0.0) == pytest.approx(100.0, abs=0.1)
        assert curve.value(85.0) == pytest.approx(0.0)

    def test_曲线字典也能直接求值(self, catalog):
        raw = catalog.get("gold").params["curves"]["PEDG_0002_1_4"]
        assert curve_value(raw, 0.0) == pytest.approx(0.5)
        assert curve_value(raw, 230.0) == pytest.approx(0.0)


class TestDigest:
    def test_同一份参数指纹稳定(self, catalog):
        assert catalog.get("gold").digest() == catalog.get("gold").digest()

    def test_两套特效指纹不同(self, catalog):
        assert catalog.get("gold").digest() != catalog.get("snow").digest()
