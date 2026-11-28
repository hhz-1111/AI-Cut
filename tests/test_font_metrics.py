"""真实字宽解析的回归测试（用仓库自带的字体文件）。"""

from pathlib import Path

from server.infra.render.font_metrics import advance_em

FONT = Path(__file__).resolve().parent.parent / "assets/fonts/SourceHanSansCN-Heavy.otf"


def test_中文字宽接近1em():
    assert 0.9 < advance_em(FONT, "中") < 1.1


def test_英文比中文窄():
    assert advance_em(FONT, "A") < advance_em(FONT, "中")


def test_一段字等于逐字相加():
    text = "A中B文"
    total = sum(advance_em(FONT, char) for char in text)

    assert abs(advance_em(FONT, text) - total) < 1e-6


def test_字体文件不存在返回0():
    assert advance_em(Path("not-a-font.ttf"), "中") == 0.0
