"""网络层抖动（响应读一半）要当可重试错误，不能把整条配镜炸掉。"""

import http.client

import pytest

from server.infra.video import vision


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_incomplete_read_retries_then_succeeds(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise http.client.IncompleteRead(b"")
        return _Response(b'{"ok": true}')

    monkeypatch.setattr(vision, "open_url", fake_urlopen)
    assert vision.post({"model": "x"}, key="k", attempts=2) == {"ok": True}
    assert len(calls) == 2


def test_incomplete_read_gives_human_error_after_retries(monkeypatch):
    def fake_urlopen(request, timeout):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(vision, "open_url", fake_urlopen)
    with pytest.raises(vision.VisionUnavailable, match="连不上模型服务"):
        vision.post({"model": "x"}, key="k", attempts=2)
