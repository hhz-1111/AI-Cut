"""代理预热队列：同一素材不重复排队，失败不影响后续请求。"""

import threading
import time

from server.infra.media import proxy_prewarm


def test_同一素材只排一次(tmp_path, monkeypatch):
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    started = threading.Event()
    release = threading.Event()
    calls = []

    def fake_proxy(workspace, path, codec, profile):
        calls.append(path)
        started.set()
        release.wait(2)
        return tmp_path / "proxy.mp4"

    monkeypatch.setattr(proxy_prewarm, "proxy_of", fake_proxy)
    assert proxy_prewarm.request(tmp_path, source, "h264") is True
    assert started.wait(2)
    assert proxy_prewarm.request(tmp_path, source, "h264") is False
    release.set()
    time.sleep(0.1)

    assert len([path for path in calls if path == source]) == 1
