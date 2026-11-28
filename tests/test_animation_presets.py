"""字幕动画的规格与预设表。

盯三件事：
  1. 默认值就是用户要的（默认 0.5 秒；最短 0 秒、最长=这一行的帧数）
  2. 动画时长会被"这一行放得下"夹住（新口径：不超过 line_frames，不再留 6 帧）
  3. 预设表写坏了要报清楚（第几个预设、哪条轨道、哪个字段）
"""

import json
from fractions import Fraction
from pathlib import Path

import pytest

from server.domain.subtitle.animation_preset_io import load_catalog
from server.domain.subtitle.animation_presets import AnimationCatalog
from server.domain.subtitle.animation_spec import (
    AnimationPolicy,
    AnimationSpec,
    fit_to_line,
    resolve_frames,
    seconds_of,
)

FPS30 = Fraction(30, 1)
FPS2997 = Fraction(30000, 1001)
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"


class TestAnimationSpec:
    def test_默认不加动画(self):
        spec = AnimationSpec()

        assert spec.is_none is True
        assert spec.frames is None
        assert spec.to_dict() == {"preset": "none"}

    def test_空对象当没写(self):
        assert AnimationSpec.from_dict({}).is_none is True
        assert AnimationSpec.from_dict(None).is_none is True

    def test_不认识的字段要报出来(self):
        with pytest.raises(ValueError, match="不认识的字段"):
            AnimationSpec.from_dict({"preset": "弹入", "dur": 15})

    def test_帧数必须是整数(self):
        with pytest.raises(ValueError, match="帧数要是整数"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": 15.5})

    def test_布尔值不算整数(self):
        with pytest.raises(ValueError, match="帧数要是整数"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": True})

    def test_整数值的浮点认成整数(self):
        assert AnimationSpec.from_dict({"preset": "弹入", "frames": 15.0}).frames == 15

    def test_帧数写0就是有预设但0秒(self):
        spec = AnimationSpec.from_dict({"preset": "弹入", "frames": 0})

        assert spec.frames == 0
        assert spec.to_dict() == {"preset": "弹入", "frames": 0}
        assert spec.is_none is True       # 选着预设但时长 0，渲染同没动画

    def test_帧数超上限要报(self):
        with pytest.raises(ValueError, match="0~600"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": 601})

    def test_帧数写负数是非法(self):
        with pytest.raises(ValueError, match="0~600"):
            AnimationSpec.from_dict({"preset": "弹入", "frames": -5})

    def test_写了帧数才写进dict(self):
        assert AnimationSpec.from_dict(
            {"preset": "弹入", "frames": 15}).to_dict() == {"preset": "弹入", "frames": 15}

    def test_默认时长按帧率换算(self):
        policy = AnimationPolicy()

        assert resolve_frames(AnimationSpec(preset="弹入"), FPS30, policy) == 15
        assert resolve_frames(AnimationSpec(preset="弹入"), FPS2997, policy) == 15

    def test_显式帧数优先(self):
        policy = AnimationPolicy()

        assert resolve_frames(AnimationSpec(preset="弹入", frames=9), FPS30, policy) == 9

    def test_秒数显示保留两位(self):
        assert seconds_of(15, FPS30) == 0.5
        assert seconds_of(9, FPS30) == 0.3


class TestFitToLine:
    """新口径（对齐剪映）：最长 = 这一行帧数，最短 = 0，不再留 6 帧完整显示。"""

    policy = AnimationPolicy()

    def test_正常长度不动(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入"), FPS30, 60, self.policy)

        assert warning == ""
        assert spec.frames == 15

    def test_比行还长就夹到行时长并提醒(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=21),
                                    FPS30, 20, self.policy)

        assert spec.preset == "弹入"
        assert spec.frames == 20          # 上限就是这一行自己的 20 帧
        assert "这一行只有 20 帧" in warning

    def test_比行短多少就是多少_不再拉长并提醒(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=3),
                                    FPS30, 60, self.policy)

        assert spec.frames == 3
        assert warning == ""

    def test_行只有1帧也能放1帧(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入"), FPS30, 1, self.policy)

        assert spec.frames == 1
        assert "太长" in warning

    def test_行0帧就0帧_不提醒(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入"), FPS30, 0, self.policy)

        assert spec.frames == 0
        assert spec.is_none is True
        assert warning == ""

    def test_没开动画就不管(self):
        spec, warning = fit_to_line(AnimationSpec(), FPS30, 5, self.policy)

        assert spec.is_none is True
        assert warning == ""

    def test_显式0帧保留预设不提醒(self):
        spec, warning = fit_to_line(AnimationSpec(preset="弹入", frames=0),
                                    FPS30, 90, self.policy)

        assert spec.preset == "弹入"
        assert spec.frames == 0
        assert warning == ""

    def test_慢动画用剪映默认的两秒(self):
        spec, warning = fit_to_line(AnimationSpec(preset="wave_in"), FPS30, 90, self.policy,
                                    preset_default_sec=Fraction(2, 1),
                                    preset_max_sec=Fraction(2, 1))

        assert spec.frames == 60          # 2 秒 @30fps
        assert warning == ""

    def test_慢动画也不能超过整行(self):
        spec, warning = fit_to_line(AnimationSpec(preset="wave_in"), FPS30, 40, self.policy,
                                    preset_default_sec=Fraction(2, 1),
                                    preset_max_sec=Fraction(2, 1))

        assert spec.frames == 40          # 老口径是 40-6=34，新口径直接铺满
        assert "这一行只有 40 帧" in warning


class TestCatalog:
    @pytest.fixture()
    def catalog(self) -> AnimationCatalog:
        return load_catalog(CONFIG)

    def test_时长策略已经是新口径(self, catalog):
        """最短 0 秒（=不播）；max_sec/default_sec 保留为兼容信息。"""
        assert float(catalog.policy.min_sec) == 0.0
        assert float(catalog.policy.max_sec) == 0.7
        assert float(catalog.policy.default_sec) == 0.5
        assert catalog.policy.min_hold_frames == 0

    def test_首批预设都在(self, catalog):
        names = [preset.name for preset in catalog.presets]

        for required in ("渐显", "向上滑动", "弹入", "缩小", "缩小 II",
                         "放大", "打字机 I", "向上擦除", "跃进", "波浪弹入"):
            assert required in names

    def test_每条轨道首帧0末帧1(self, catalog):
        for preset in catalog.presets:
            for track, keys in preset.tracks.items():
                assert keys[0].at == 0.0, f"{preset.name} 的 {track} 首帧不是 0"
                assert keys[-1].at == 1.0, f"{preset.name} 的 {track} 末帧不是 1"
                assert [key.at for key in keys] == sorted(key.at for key in keys)

    def test_弹入用剪映读出来的两段缩放(self, catalog):
        keys = catalog.get("pop_in").tracks["scale"]

        assert [round(key.at, 2) for key in keys] == [0.0, 0.57, 1.0]
        assert [round(key.value, 2) for key in keys] == [0.0, 1.1, 1.0]
        assert keys[0].ease == (0.0, 0.0, 0.51, 1.0)
        assert keys[1].ease == (0.2, 0.0, 0.13, 1.0)

    def test_缩小II是很夸张的十倍缩回(self, catalog):
        keys = catalog.get("shrink_in_2").tracks["scale"]

        assert keys[0].value == 10.0
        assert keys[1].value == 1.0

    def test_擦除类带方向(self, catalog):
        assert catalog.get("typewriter_1").clip_direction == "ltr"
        assert catalog.get("wipe_up").clip_direction == "btt"

    def test_打字机是逐字硬出现_不靠擦除(self, catalog):
        preset = catalog.get("typewriter_1")

        assert preset.char_reveal is True
        assert preset.tracks == {}
        assert catalog.get("wipe_up").char_reveal is False

    def test_三个新动画都在_名字能对上剪映(self, catalog):
        assert catalog.by_name("弹簧").id == "spring_in"
        assert catalog.by_name("金粉飘落").id == "gold_in"
        assert catalog.by_name("冰雪飘动").id == "snow_in"
        assert catalog.get("gold_in").particles is not None
        assert catalog.get("snow_in").particles is not None

    def test_弹簧是阻尼正弦_过冲后回弹(self, catalog):
        values = [key.value for key in catalog.get("spring_in").tracks["scale"]]

        assert max(values) > 1.3        # 冲到 1.35
        assert min(values) < 0.9        # 再压到 0.88
        assert abs(values[-1] - 1.0) < 0.01

    def test_粒子颜色必须带结尾与号(self, tmp_path):
        preset = _one_preset(particles={"count": 8, "size": 0.05,
                                       "color": "&H00FFFFFF"})

        with pytest.raises(ValueError, match="BBGGRR"):
            load_catalog(_write(tmp_path, preset))

    def test_按id取不到要列出可用的(self, catalog):
        with pytest.raises(ValueError, match="渐显"):
            catalog.get("不存在的动画")

    def test_按剪映名字也能找到(self, catalog):
        assert catalog.by_name("缩小 II").id == "shrink_in_2"
        assert catalog.by_name("打字机I").id == "typewriter_1"
        assert catalog.by_name("没有这个") is None

    def test_解析spec拿到预设(self, catalog):
        preset = catalog.resolve(AnimationSpec.from_dict({"preset": "pop_in"}))

        assert preset is not None
        assert preset.name == "弹入"
        assert catalog.resolve(AnimationSpec()) is None

    def test_给界面的下拉字段齐(self, catalog):
        options = catalog.options()

        assert len(options) == len(catalog.presets)
        first = options[0]
        assert set(first) == {"id", "name", "default_sec", "max_sec", "per_char",
                              "char_reveal", "tracks"}
        assert first["tracks"] == sorted(first["tracks"])

    def test_普通预设默认半秒_慢动画用剪映默认(self, catalog):
        normal = ("fade_in", "slide_up", "pop_in", "shrink_in", "shrink_in_2",
                  "enlarge_in", "typewriter_1", "wipe_up")

        for preset_id in normal:
            assert float(catalog.get(preset_id).default_sec) == 0.5
        assert float(catalog.get("wave_in").default_sec) == 2.0
        assert float(catalog.get("leap_in").default_sec) == 1.2

    def test_波浪和跃进是逐字动画(self, catalog):
        wave = catalog.get("wave_in")
        leap = catalog.get("leap_in")

        assert wave.is_per_char is True
        assert wave.per_char.char_ratio == 0.5
        assert wave.per_char.spread == 0.5
        assert leap.is_per_char is True
        assert catalog.get("pop_in").is_per_char is False

    def test_慢动画有自己的时长上限(self, catalog):
        assert float(catalog.get("wave_in").max_sec) == 2.0
        assert float(catalog.get("leap_in").max_sec) == 1.2
        assert catalog.get("pop_in").max_sec is None

    def test_回弹缓动的y可以超过1(self, catalog):
        keys = catalog.get("wave_in").tracks["move_y"]

        assert keys[1].ease == (0.37, 0.0, 0.48, 1.36)


def _write(tmp_path, data) -> Path:
    target = tmp_path / "text_animations.json"
    target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return target


def _one_preset(**overrides) -> dict:
    preset = {
        "id": "ok",
        "name": "能跑",
        "tracks": {"alpha": [{"at": 0.0, "value": 0.0}, {"at": 1.0, "value": 1.0}]},
    }
    preset.update(overrides)
    return {"presets": [preset]}


class TestBrokenCatalog:
    def test_文件不存在就当没有动画(self, tmp_path):
        catalog = load_catalog(tmp_path / "没有这个文件.json")

        assert catalog.is_empty is True
        assert catalog.policy.min_hold_frames == 0
        assert float(catalog.policy.min_sec) == 0.0

    def test_json写坏了要带路径(self, tmp_path):
        target = tmp_path / "text_animations.json"
        target.write_text("{坏掉的", encoding="utf-8")

        with pytest.raises(ValueError, match="读不出来"):
            load_catalog(target)

    def test_id重复要报(self, tmp_path):
        data = {"presets": [
            {"id": "dup", "name": "A", "tracks": {"alpha": [{"at": 0, "value": 0},
                                                            {"at": 1, "value": 1}]}},
            {"id": "dup", "name": "B", "tracks": {"alpha": [{"at": 0, "value": 0},
                                                            {"at": 1, "value": 1}]}},
        ]}

        with pytest.raises(ValueError, match="id 重复"):
            load_catalog(_write(tmp_path, data))

    def test_没写轨道要报(self, tmp_path):
        with pytest.raises(ValueError, match="没有 tracks"):
            load_catalog(_write(tmp_path, _one_preset(tracks={})))

    def test_时间点乱序要报(self, tmp_path):
        tracks = {"alpha": [{"at": 0.0, "value": 0.0}, {"at": 0.8, "value": 1.0},
                            {"at": 0.5, "value": 1.0}, {"at": 1.0, "value": 1.0}]}

        with pytest.raises(ValueError, match="从小到大"):
            load_catalog(_write(tmp_path, _one_preset(tracks=tracks)))

    def test_首帧不是0要报(self, tmp_path):
        tracks = {"alpha": [{"at": 0.2, "value": 0.0}, {"at": 1.0, "value": 1.0}]}

        with pytest.raises(ValueError, match="第一帧要从 at=0"):
            load_catalog(_write(tmp_path, _one_preset(tracks=tracks)))

    def test_末帧不是1要报(self, tmp_path):
        tracks = {"alpha": [{"at": 0.0, "value": 0.0}, {"at": 0.9, "value": 1.0}]}

        with pytest.raises(ValueError, match="最后一帧要 at=1"):
            load_catalog(_write(tmp_path, _one_preset(tracks=tracks)))

    def test_不认识的轨道要报(self, tmp_path):
        tracks = {"wobble": [{"at": 0.0, "value": 0.0}, {"at": 1.0, "value": 1.0}]}

        with pytest.raises(ValueError, match="不认识的轨道"):
            load_catalog(_write(tmp_path, _one_preset(tracks=tracks)))

    def test_缓动不是四个数要报(self, tmp_path):
        tracks = {"alpha": [{"at": 0.0, "value": 0.0, "ease": [0.1, 0.2]},
                            {"at": 1.0, "value": 1.0}]}

        with pytest.raises(ValueError, match="四个数"):
            load_catalog(_write(tmp_path, _one_preset(tracks=tracks)))

    def test_缓动的x超出0到1要报(self, tmp_path):
        tracks = {"alpha": [{"at": 0.0, "value": 0.0, "ease": [1.5, 0.0, 0.5, 1.0]},
                            {"at": 1.0, "value": 1.0}]}

        with pytest.raises(ValueError, match="x1/x2 要在 0~1"):
            load_catalog(_write(tmp_path, _one_preset(tracks=tracks)))

    def test_逐字比例之和不能超过1(self, tmp_path):
        preset = _one_preset(per_char={"char_ratio": 0.9, "spread": 0.5})

        with pytest.raises(ValueError, match="不能超过 1"):
            load_catalog(_write(tmp_path, preset))

    def test_逐字的char_ratio要大于0(self, tmp_path):
        preset = _one_preset(per_char={"char_ratio": 0.0, "spread": 0.5})

        with pytest.raises(ValueError, match="要大于 0"):
            load_catalog(_write(tmp_path, preset))

    def test_策略上下限写反要报(self, tmp_path):
        data = _one_preset()
        data["policy"] = {"min_sec": 0.8, "max_sec": 0.2}

        with pytest.raises(ValueError, match="不能大于"):
            load_catalog(_write(tmp_path, data))

    def test_策略允许最短0秒(self, tmp_path):
        data = _one_preset()
        data["policy"] = {"min_sec": 0, "max_sec": 0.7, "default_sec": 0.5,
                          "min_hold_frames": 0}

        catalog = load_catalog(_write(tmp_path, data))

        assert float(catalog.policy.min_sec) == 0.0
        assert catalog.policy.min_hold_frames == 0

    def test_策略的默认时长和上限仍必须是正数(self, tmp_path):
        data = _one_preset()
        data["policy"] = {"min_sec": 0, "max_sec": 0, "default_sec": 0}

        with pytest.raises(ValueError, match="要大于 0"):
            load_catalog(_write(tmp_path, data))

    def test_默认时长超出区间要报(self, tmp_path):
        data = _one_preset()
        data["policy"] = {"min_sec": 0.2, "max_sec": 0.7, "default_sec": 0.9}

        with pytest.raises(ValueError, match="要落在"):
            load_catalog(_write(tmp_path, data))
