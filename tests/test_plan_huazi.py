"""施工单层面：花字行不进 ASS、施工单带花字条目、配置缺失时画面一个字都不变。"""

from pathlib import Path

from golden import timeline_fixture as fixture
from server.domain.subtitle import load_catalog, load_huazi_catalog

ROOT = Path(__file__).resolve().parents[1]
HUAZI_CONFIG = ROOT / "config" / "huazi_styles.json"
ANIMATION_CONFIG = ROOT / "config" / "text_animations.json"


def huazi_catalog():
    return load_huazi_catalog(HUAZI_CONFIG)


def subtitles_with_huazi(animation: dict | None = None) -> dict:
    # 行落在夹具默认空镜区间 [100,160) 里：普通工程只烧空镜区间内的字幕
    first = {"id": "s1", "start_frame": 100, "end_frame": 130,
             "text": "今天这个价格", "huazi": {"style": "blue_red"}}
    if animation:
        first["animation"] = animation
    return {"enabled": True, "lines": [
        first,
        {"id": "s2", "start_frame": 130, "end_frame": 160, "text": "普通字幕"},
    ]}


def convert(tmp_path, subtitles: dict, **options):
    return fixture.convert(fixture.timeline(subtitles=subtitles), tmp_path, **options)


def test_花字行不写进ASS_否则会重影(tmp_path):
    convert(tmp_path, subtitles_with_huazi(), huazi_catalog=huazi_catalog())

    content = (tmp_path / "subtitle.ass").read_text(encoding="utf-8")
    assert "今天这个价格" not in content
    assert "普通字幕" in content


def test_施工单带花字条目(tmp_path):
    result = convert(tmp_path, subtitles_with_huazi(), huazi_catalog=huazi_catalog())

    overlays = result.plan.huazi_overlays
    assert len(overlays) == 1
    assert overlays[0].style_id == "blue_red"
    assert (overlays[0].start_frame, overlays[0].end_frame) == (100, 130)
    assert overlays[0].ink_height > 0


def test_没配样式表_画面一个字都不变(tmp_path):
    result = convert(tmp_path, subtitles_with_huazi())

    content = (tmp_path / "subtitle.ass").read_text(encoding="utf-8")
    assert "今天这个价格" in content
    assert result.plan.huazi_overlays == []


def test_样式id写坏_提醒一句并退回普通字幕(tmp_path):
    broken = {"enabled": True, "lines": [
        {"id": "s1", "start_frame": 100, "end_frame": 160, "text": "今天这个价格",
         "huazi": {"style": "不存在的样式"}}]}
    result = convert(tmp_path, broken, huazi_catalog=huazi_catalog())

    assert any(item.code == "SUBTITLE_HUAZI_UNKNOWN" for item in result.warnings)
    content = (tmp_path / "subtitle.ass").read_text(encoding="utf-8")
    assert "今天这个价格" in content


def test_花字和入场动画同时绑_动画参数进花字条目(tmp_path):
    """花字现在能叠入场动画：花字条目要带上预设和帧数，不再提示"动画不生效"。"""
    result = convert(tmp_path, subtitles_with_huazi({"preset": "fade_in", "frames": 15}),
                     huazi_catalog=huazi_catalog(),
                     animation_catalog=load_catalog(ANIMATION_CONFIG))

    assert not any(item.code == "SUBTITLE_HUAZI_ANIMATION" for item in result.warnings)
    overlay = result.plan.huazi_overlays[0]
    assert overlay.animation_preset == "fade_in"
    assert overlay.animation_frames == 15
