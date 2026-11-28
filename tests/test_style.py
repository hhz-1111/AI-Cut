"""空镜思路（剪辑风格）的统计测试：数字要能算、能比、能解释。"""

from server.domain.video.style import (
    StyleProfile,
    StyleUnit,
    known_strategy,
    style_distance,
)


def unit(strategy: str, frames: int = 90, intents=(), scene: str = "", text: str = ""):
    return StyleUnit(text=text, scene=scene, strategy=strategy,
                     intents=tuple(intents), frames=frames)


def profile(film: str, units) -> StyleProfile:
    return StyleProfile.from_units(film, units)


def test_思路分布和节奏算得出来():
    got = profile("v01", [unit("老师本人示范", 90), unit("老师本人示范", 120),
                          unit("对镜展示身材", 60)])

    assert got.units == 3
    assert dict(got.strategy_counts) == {"老师本人示范": 2, "对镜展示身材": 1}
    assert got.mean_shot_sec == 3.0
    assert got.min_shot_sec == 2.0 and got.max_shot_sec == 4.0


def test_最爱用的排前面():
    got = profile("v01", [unit("对镜展示身材"), unit("老师本人示范"), unit("老师本人示范")])

    assert got.preferred(2) == ("老师本人示范", "对镜展示身材")
    assert got.weight_of("对镜展示身材") == 1 / 3
    assert got.weight_of("户外运动") == 0.0


def test_人话总结里有数字和偏好():
    brief = profile("v01", [unit("老师本人示范", 90), unit("对镜展示身材", 60,
                                                            intents=("身材变化",))]).brief()

    assert "2 个原片空镜" in brief
    assert "平均 2.5 秒" in brief
    assert "老师本人示范" in brief
    assert "身材变化" in brief


def test_不同剪辑人的思路距离不为零():
    """同一条文案、不同片子配不同画面 —— 距离要能量出来，不是嘴上说说。"""
    first = profile("v03", [unit("对镜展示身材"), unit("对镜展示身材")])
    second = profile("v05", [unit("老师本人示范"), unit("老师本人示范")])

    assert style_distance(first, second) == 1.0


def test_思路一样距离就是零():
    first = profile("a", [unit("老师本人示范"), unit("素人动作")])
    second = profile("b", [unit("素人动作"), unit("老师本人示范")])

    assert style_distance(first, second) == 0.0


def test_分类名原样保留_不再按全局词表清洗():
    assert known_strategy("乱写的") == "乱写的"
    assert known_strategy(" 示例老师甲老师单人体式 ") == "示例老师甲老师单人体式"


def test_空片不炸():
    got = profile("空", [])

    assert got.units == 0
    assert "没有可参考" in got.brief()
    assert got.preferred() == ()
