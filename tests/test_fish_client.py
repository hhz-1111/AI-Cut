"""Fish Audio 客户端：分页、只要自己的音色、样本下载、TTS 请求形状、中文报错。

不真发网络：注入一个假 opener，把发出去的请求录下来再断言。
"""

import json
import urllib.error
import urllib.parse
import urllib.request

import pytest

from server.infra.digital_human import fish
from server.infra.digital_human.fish import FishClient, FishError

KEY = "fish-test-key"


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class FakeOpener:
    """按顺序回放响应；也可以每次 open 都抛同一个异常。"""

    def __init__(self, responses=None, error: Exception | None = None) -> None:
        self.responses = list(responses or [])
        self.error = error
        self.calls: list[dict] = []

    def open(self, request, timeout=None):
        self.calls.append({
            "url": request.full_url,
            "method": request.get_method(),
            "headers": _headers(request),
            "body": request.data,
            "timeout": timeout,
        })
        if self.error is not None:
            raise self.error
        if not self.responses:
            raise AssertionError("假 opener 没有剩余响应")
        return FakeResponse(self.responses.pop(0))


def _headers(request) -> dict:
    return {key.lower(): value for key, value in request.header_items()}


def client(opener=None, **kwargs) -> FishClient:
    return FishClient(KEY, opener=opener or FakeOpener(), **kwargs)


def page(rows: list[dict], has_more: bool | None = False) -> bytes:
    payload: dict = {"items": rows}
    if has_more is not None:
        payload["has_more"] = has_more
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def voice(vid: str = "v1", title: str = "小美", **extra) -> dict:
    row = {"_id": vid, "title": title, "state": "trained", "languages": ["zh"],
           "samples": [], "created_at": "2026-11-01T00:00:00Z"}
    row.update(extra)
    return row


def query_of(call: dict) -> dict[str, list[str]]:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(call["url"]).query)


class TestListVoices:
    def test_分页取完并且只要自己的音色(self):
        opener = FakeOpener([page([voice("v1"), voice("v2")], True),
                             page([voice("v3")], False)])

        voices = client(opener).list_voices()

        assert [item.id for item in voices] == ["v1", "v2", "v3"]
        assert len(opener.calls) == 2
        for number, call in enumerate(opener.calls, start=1):
            url = urllib.parse.urlsplit(call["url"])
            assert url.path == "/model"
            assert url.hostname == "api.fish.audio"
            query = query_of(call)
            assert query["self"] == ["true"]
            assert query["page_size"] == ["100"]
            assert query["sort_by"] == ["created_at"]
            assert query["page_number"] == [str(number)]
            assert call["headers"]["authorization"] == f"Bearer {KEY}"

    def test_解析字段(self):
        opener = FakeOpener([page([voice(
            "v9", "  温柔女声 ", state="created",
            languages=["zh", "en"],
            samples=[{"audio": "https://cdn.example/a.mp3", "text": "你好"},
                     {"audio": ""}],
        )], None)])

        row = client(opener).list_voices()[0]

        assert row.id == "v9"
        assert row.title == "温柔女声"
        assert row.state == "created"
        assert row.languages == ("zh", "en")
        assert row.samples == ("https://cdn.example/a.mp3",)
        assert row.sample_url == "https://cdn.example/a.mp3"
        assert row.created_at == "2026-11-01T00:00:00Z"
        assert row.to_dict()["languages"] == ["zh", "en"]

    def test_没有样本时_sample_url_为空(self):
        opener = FakeOpener([page([voice("v1", samples=[])], None)])

        assert client(opener).list_voices()[0].sample_url == ""

    def test_has_more_一直是_true_也不会死循环(self, monkeypatch):
        monkeypatch.setattr(fish, "MAX_PAGES", 3)
        opener = FakeOpener([page([voice("v1")], True) for _ in range(10)])

        voices = client(opener).list_voices()

        assert len(opener.calls) == 3
        assert [item.id for item in voices] == ["v1", "v1", "v1"]

    def test_返回结构不对给中文(self):
        opener = FakeOpener([json.dumps({"total": 3}).encode("utf-8")])

        with pytest.raises(FishError, match="items"):
            client(opener).list_voices()

    def test_返回不是_JSON_给中文(self):
        opener = FakeOpener([b"<html>bad gateway</html>"])

        with pytest.raises(FishError, match="不是 JSON"):
            client(opener).list_voices()


class TestFetchSample:
    def test_下载样本并返回字节(self):
        opener = FakeOpener([b"ID3-fake-mp3"])

        data = client(opener).fetch_sample("https://cdn.example/a.mp3")

        assert data == b"ID3-fake-mp3"
        call = opener.calls[0]
        assert call["url"] == "https://cdn.example/a.mp3"
        assert call["method"] == "GET"
        # 样本在第三方 CDN 上，不能把 key 带过去
        assert "authorization" not in call["headers"]

    def test_空地址报中文且不发请求(self):
        opener = FakeOpener()

        with pytest.raises(FishError, match="没有试听样本"):
            client(opener).fetch_sample("   ")

        assert opener.calls == []

    def test_下载失败报中文(self):
        error = urllib.error.HTTPError("https://cdn.example/a.mp3", 404,
                                       "Not Found", None, None)
        opener = FakeOpener(error=error)

        with pytest.raises(FishError, match="HTTP 404"):
            client(opener).fetch_sample("https://cdn.example/a.mp3")


class TestSynthesize:
    def test_请求头和超时(self):
        opener = FakeOpener([b"ID3-mp3"])

        data = client(opener).synthesize("你好，世界", "voice-1")

        assert data == b"ID3-mp3"
        call = opener.calls[0]
        assert call["url"] == "https://api.fish.audio/v1/tts"
        assert call["method"] == "POST"
        assert call["headers"]["authorization"] == f"Bearer {KEY}"
        assert call["headers"]["content-type"] == "application/json"
        assert call["headers"]["model"] == "s2.1-pro-free"
        assert call["timeout"] == 90.0

    def test_请求体字段(self):
        opener = FakeOpener([b"ID3-mp3"])

        client(opener).synthesize("你好，世界", "voice-1")

        body = json.loads(opener.calls[0]["body"])
        assert body["text"] == "你好，世界"
        assert body["reference_id"] == "voice-1"
        assert body["format"] == "mp3"
        assert body["sample_rate"] == 44100
        assert body["mp3_bitrate"] == 128
        assert body["normalize"] is True
        assert body["language"] == "zh-CN"
        assert body["prosody"] == {"speed": 1.0, "volume": 0.0,
                                   "normalize_loudness": True}

    def test_自定义语速音量和模型(self):
        opener = FakeOpener([b"ID3-mp3"])

        client(opener).synthesize("你好", "voice-1", speed=1.2, volume=3.0,
                                  model="s2.1-pro", timeout=12)

        call = opener.calls[0]
        body = json.loads(call["body"])
        assert body["prosody"]["speed"] == 1.2
        assert body["prosody"]["volume"] == 3.0
        assert call["headers"]["model"] == "s2.1-pro"
        assert call["timeout"] == 12.0

    def test_空文案或空音色报中文且不发请求(self):
        opener = FakeOpener()

        with pytest.raises(FishError, match="文案是空的"):
            client(opener).synthesize("", "voice-1")
        with pytest.raises(FishError, match="没选音色"):
            client(opener).synthesize("你好", " ")

        assert opener.calls == []


@pytest.mark.parametrize("code, needle", [
    (401, "API key 无效"),
    (403, "API key 无效"),
    (402, "余额不足"),
    (429, "限流"),
    (500, "服务出错"),
    (503, "服务出错"),
])
def test_HTTP_错误翻成中文(code: int, needle: str):
    error = urllib.error.HTTPError("https://api.fish.audio/model", code,
                                   "boom", None, None)
    opener = FakeOpener(error=error)

    with pytest.raises(FishError, match=needle) as info:
        client(opener).list_voices()

    assert KEY not in str(info.value)


def test_超时提示检查网络和代理():
    opener = FakeOpener(error=TimeoutError("timed out"))

    with pytest.raises(FishError, match="没响应"):
        client(opener).list_voices()


def test_连不上提示检查_VPN_代理():
    opener = FakeOpener(error=urllib.error.URLError("connection refused"))

    with pytest.raises(FishError, match="连不上"):
        client(opener).list_voices()


def test_代理只作用于本客户端():
    opener = fish._build_opener("http://127.0.0.1:7890")

    handlers = [item for item in opener.handlers
                if isinstance(item, urllib.request.ProxyHandler)]
    assert len(handlers) == 1
    assert handlers[0].proxies == {"http": "http://127.0.0.1:7890",
                                   "https": "http://127.0.0.1:7890"}


def test_构造时_proxy_可以按位置传():
    client_obj = FishClient(KEY, "http://127.0.0.1:7890", opener=FakeOpener())

    assert client_obj.proxy == "http://127.0.0.1:7890"
