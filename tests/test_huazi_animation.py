"""花字逐字动画：曲线翻译对不对（和字幕动画同一套节奏）。"""

from server.domain.render.huazi_animation import motion_at, motions
from server.domain.subtitle import load_catalog

CONFIG = "config/text_animations.json"


def preset_of(preset_id: str):
    return load_catalog(CONFIG).get(preset_id)


def test_渐显每字透明度从0到1():
    sample = motions(preset_of("fade_in"), "文本", 15, 153.0)
    assert len(sample) == 2
    assert motion_at(sample[0], 0).alpha < 0.05
    assert motion_at(sample[0], 15).alpha > 0.95


def test_逐字动画起步时间错开():
    sample = motions(preset_of("wave_in"), "默认文本", 30, 153.0)
    assert len(sample) == 4
    starts = [points[0][0] for points in sample]
    assert starts == sorted(starts) and starts[0] == 0
    assert starts[-1] > starts[0], "逐字预设后面的字要晚点动"


def test_位移按字高换算成像素():
    sample = motions(preset_of("slide_up"), "文本", 15, 100.0)
    top = motion_at(sample[0], 0)
    assert top.dy != 0, "向上滑动开头要有位移"
    taller = motions(preset_of("slide_up"), "文本", 15, 200.0)
    assert abs(motion_at(taller[0], 0).dy - 2 * top.dy) < 0.01 * abs(top.dy) + 1e-6


def test_没有预设就是不动():
    sample = motions(None, "文本", 30, 100.0)
    assert motion_at(sample[1], 10) == motion_at(sample[0], 0)
    assert motion_at(sample[0], 5).alpha == 1.0
