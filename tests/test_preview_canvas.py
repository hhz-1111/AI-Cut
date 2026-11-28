"""预览画质三档的烘焙画布：540/720 缩、1080=工程画布，不放大、宽偶数化。"""

import pytest

from server.api.preview_effects import PREVIEW_QUALITIES, _preview_canvas


@pytest.mark.parametrize("quality,expected", [
    (540, (304, 540)),
    (720, (406, 720)),
    (1080, (1080, 1920)),
])
def test_三档画布尺寸(quality, expected):
    assert _preview_canvas((1080, 1920), quality) == expected


def test_工程画布更小就不放大():
    assert _preview_canvas((640, 360), 540) == (640, 360)
    assert _preview_canvas((640, 360), 1080) == (640, 360)


def test_540_720_宽度偶数化():
    width, height = _preview_canvas((1081, 1921), 540)
    assert width % 2 == 0 and height == 540
    width, height = _preview_canvas((721, 1281), 720)
    assert width % 2 == 0 and height == 720


def test_1080就是工程画布原尺寸():
    assert _preview_canvas((1081, 1921), 1080) == (1081, 1921)


def test_非法档位报错():
    assert PREVIEW_QUALITIES == (540, 720, 1080)
    with pytest.raises(ValueError, match="540/720/1080"):
        _preview_canvas((1080, 1920), 360)
