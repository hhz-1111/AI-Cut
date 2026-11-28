"""花字样式表的读取与报错（不碰像素）。"""

import json
from pathlib import Path

import pytest

from server.domain.subtitle import HuaziCatalog, load_huazi_catalog

GOOD = {
    "version": 1,
    "styles": [{
        "id": "blue_red", "name": "蓝底红底", "kind": "sdf", "font": "特黑体",
        "sdf": {
            "unit_ratio": 1.006, "offset_ratio": 1.021,
            "layers": [
                {"scale": 0.14, "offset": [0.0, -0.1], "color": "#0921B0"},
                {"scale": 0.0, "offset": [0.0, 0.0], "color": "#F8F8FC",
                 "outline_scale": 0.01, "outline_color": "#000000"},
            ],
        },
    }],
}


def write(tmp_path, data) -> object:
    target = tmp_path / "huazi.json"
    target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return target


def test_文件不存在就是空表_出片不能因为少个配置就挂(tmp_path):
    assert load_huazi_catalog(tmp_path / "没有这个文件.json").is_empty
    assert load_huazi_catalog(None).is_empty


def test_正常文件能读出来_单位比例和层数都对(tmp_path):
    catalog = load_huazi_catalog(write(tmp_path, GOOD))

    style = catalog.get("blue_red")
    assert style.name == "蓝底红底"
    assert style.unit_ratio == pytest.approx(1.006)
    assert style.offset_ratio == pytest.approx(1.021)
    assert [layer.color for layer in style.layers] == ["#0921B0", "#F8F8FC"]


def test_要不到的样式_报错里列出可用的(tmp_path):
    catalog = load_huazi_catalog(write(tmp_path, GOOD))

    with pytest.raises(ValueError) as info:
        catalog.get("yellow")

    assert "blue_red" in str(info.value)


def test_颜色写错_报清楚第几个样式哪个字段(tmp_path):
    broken = json.loads(json.dumps(GOOD))
    broken["styles"][0]["sdf"]["layers"][0]["color"] = "红色"

    with pytest.raises(ValueError) as info:
        load_huazi_catalog(write(tmp_path, broken))

    assert "第 1 层" in str(info.value)
    assert "color" in str(info.value)


def test_id重复要拦住(tmp_path):
    duplicated = json.loads(json.dumps(GOOD))
    duplicated["styles"].append(duplicated["styles"][0])

    with pytest.raises(ValueError) as info:
        load_huazi_catalog(write(tmp_path, duplicated))

    assert "重复" in str(info.value)


def test_没有层也能读_但渲染时会当空表处理(tmp_path):
    broken = json.loads(json.dumps(GOOD))
    broken["styles"][0]["sdf"]["layers"] = []

    with pytest.raises(ValueError) as info:
        load_huazi_catalog(write(tmp_path, broken))

    assert "至少一层" in str(info.value)


def test_默认值_不给就是空表对象():
    assert isinstance(load_huazi_catalog(None), HuaziCatalog)


def test_仓库里的样式表五套都能读():
    """真配置必须能读出来：蓝底/黄底 + 三套新花字（渐变/多描边/贴图）。"""
    config = Path(__file__).resolve().parents[1] / "config" / "huazi_styles.json"

    catalog = load_huazi_catalog(config)

    ids = [style.id for style in catalog.styles]
    assert ids[:2] == ["blue_red", "yellow"]
    assert {"red3d", "orange_crack", "crack"} <= set(ids)
    assert catalog.get("blue_red").layers
    yellow = catalog.get("yellow")
    assert yellow.kind == "textstyle"
    assert yellow.params["units"]["stroke_ratio"] > 0
    orange = catalog.get("orange_crack")
    assert orange.layers[1].gradient.colors == ("#FE2314", "#FFEC47")
    scales = [outline.scale for outline in orange.layers[1].outlines]
    assert len(scales) == 3 and scales[0] < scales[1] < scales[2], "三层描边要由内到外递增"
    assert orange.layers[1].texture_level == 3
    assert orange.layers[1].texture


def test_渐变和多描边文字段能读(tmp_path):
    style = {
        "id": "g", "name": "渐变", "kind": "sdf",
        "sdf": {"layers": [{
            "scale": 0.0, "offset": [0.0, 0.0], "color": "#000000",
            "gradient": {"colors": ["#FF0000", "#0000FF"],
                         "percents": [0.1, 0.7], "controls": [0.4], "angle": -90},
            "outlines": [{"scale": 0.05, "gradient": {"colors": ["#FFFFFF"],
                                                      "percents": [0.0]}}],
            "smoothing": 0.01, "inner_shadow": True,
            "texture_level": 2, "texture": "huazi/x.png", "fill": True,
        }]},
    }

    layer = load_huazi_catalog(write(tmp_path, {"styles": [style]})).get("g").layers[0]

    assert layer.gradient.angle == -90
    assert layer.gradient.colors == ("#FF0000", "#0000FF")
    assert layer.gradient.controls == (0.4,)
    assert layer.outlines[0].gradient.colors == ("#FFFFFF",)
    assert layer.inner_shadow is True
    assert layer.texture == "huazi/x.png"


def test_纯参数类缺换算比例_报清楚缺哪几个(tmp_path):
    style = {
        "id": "yellow", "name": "黄底金", "kind": "textstyle",
        "textstyle": {"units": {"stroke_ratio": 1.07}, "fill": {"solid": [1, 1, 0]},
                      "strokes": [{"width": 0.06}], "shadows": [], "inner_shadows": []},
    }

    with pytest.raises(ValueError) as info:
        load_huazi_catalog(write(tmp_path, {"styles": [style]}))

    assert "units" in str(info.value)
    assert "distance_ratio" in str(info.value)
