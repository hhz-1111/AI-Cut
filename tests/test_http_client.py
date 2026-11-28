"""HTTP 出口：代理必须在每次请求时重新读（长驻服务里用户会开关 VPN）。"""

import urllib.request

from server.infra import http_client


class _FakeOpener:
    def __init__(self) -> None:
        self.timeouts: list[float] = []

    def open(self, request, timeout):
        self.timeouts.append(timeout)
        return ("response", request)


def test_每次请求都重新建opener(monkeypatch):
    built: list[tuple] = []

    def fake_build(*handlers):
        built.append(handlers)
        return _FakeOpener()

    monkeypatch.setattr(http_client.urllib.request, "build_opener", fake_build)

    first = http_client.open_url(object(), 5)
    second = http_client.open_url(object(), 7)

    assert len(built) == 2
    assert built[0] == () and built[1] == ()
    assert first[0] == "response" and second[0] == "response"


def test_显式代理只作用于这一次opener(monkeypatch):
    built: list[tuple] = []

    def fake_build(*handlers):
        built.append(handlers)
        return _FakeOpener()

    monkeypatch.setattr(http_client.urllib.request, "build_opener", fake_build)

    http_client.opener("http://127.0.0.1:7890")

    assert len(built) == 1
    assert len(built[0]) == 1
    assert isinstance(built[0][0], urllib.request.ProxyHandler)
