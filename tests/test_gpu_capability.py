"""GPU 能力探测：有 libplacebo 且 shader 真能跑才算可用。"""

from server.infra.render.gpu import current, detect


def test_本机是否支持GPU特效():
    info = current()
    if not info.libplacebo:
        import pytest
        pytest.skip("本机 ffmpeg 没编译 libplacebo")
    assert info.available, info.reason


def test_不存在的ffmpeg返回不可用():
    info = detect("")
    assert info.available is False
    assert "ffmpeg" in info.reason
