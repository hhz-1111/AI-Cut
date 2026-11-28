"""预览画质档位快照：540/720/1080 + 默认 540 语义不变（前端 previewQuality.ts 同口径）。"""

from server.api.preview_effects import DEFAULT_QUALITY, PREVIEW_QUALITIES
from server.infra.media import preview_proxy
from server.infra.media.preview_quality import (PROFILE_540P, PROFILE_720P,
                                                PROFILE_1080P, PROFILES,
                                                PREVIEW_HEIGHTS, QUALITIES)


def test_档位与默认值快照():
    assert QUALITIES == (540, 720, 1080)
    assert DEFAULT_QUALITY == 540
    assert PREVIEW_QUALITIES == (540, 720, 1080)
    assert PROFILES == ("compat", "540p", "720p", "1080p")
    assert PREVIEW_HEIGHTS == {"540p": 540, "720p": 720}


def test_preview_proxy_仍导出旧名字且指向同一对象():
    assert preview_proxy.PROFILE_540P == PROFILE_540P
    assert preview_proxy.PROFILE_720P == PROFILE_720P
    assert preview_proxy.PROFILE_1080P == PROFILE_1080P
    assert preview_proxy.PROFILES == PROFILES
    assert preview_proxy.PREVIEW_HEIGHTS == PREVIEW_HEIGHTS


def test_preview_canvas_三档与默认():
    from server.api.preview_effects import _preview_canvas

    assert _preview_canvas((1080, 1920), 540)[1] == 540
    assert _preview_canvas((1080, 1920), 720)[1] == 720
    assert _preview_canvas((1080, 1920), 1080) == (1080, 1920)
    assert _preview_canvas((1080, 1920)) == _preview_canvas((1080, 1920), 540)
