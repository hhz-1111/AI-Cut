"""HiFlyClient 单测：全程假 opener，不发真网络、不碰飞影积分。

覆盖任务要求的六类：分页、白名单命中、白名单缺失取前 5、create_by_audio、
任务状态、HTTP 错误；另加上传/下载两条链路和"别把 key 打出来"。
"""

import json
import http.client
import urllib.error

import pytest

from server.infra.digital_human import hifly

BASE = "https://hfw-api.hifly.cc"
LIST_URL = BASE + "/api/v2/hifly/avatar/list"


class FakeResponse:
    """够用的响应：read(size) 要么一次吐完，要么按 chunks 逐块吐。

    chunks 里可以放异常对象，用来模拟读到一半断网/连接被掐。
    """

    def __init__(self, body: bytes = b"", chunks=None) -> None:
        self._body = body
        self._chunks = None if chunks is None else list(chunks)

    def read(self, size=None) -> bytes:
        if self._chunks is None:
            return self._body
        if not self._chunks:
            return b""
        item = self._chunks.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Call:
    """记一次请求，方便断言走对了接口、带了什么头。"""

    def __init__(self, request, timeout) -> None:
        self.url = request.full_url
        self.method = request.get_method()
        self.headers = {key.lower(): value for key, value in request.header_items()}
        self.body = request.data
        self.timeout = timeout

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class Recorder:
    """按顺序回放的假 opener。响应不够用时会直接 IndexError，等于断言调用次数。"""

    def __init__(self, *responses) -> None:
        self._responses = list(responses)
        self.calls: list[Call] = []

    def __call__(self, request, timeout=None):
        self.calls.append(Call(request, timeout))
        item = self._responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _json(payload: dict) -> FakeResponse:
    return FakeResponse(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _client(recorder=None, key: str = "test-key") -> hifly.HiFlyClient:
    return hifly.HiFlyClient(api_key=key, opener=recorder)


def _rows(start: int, count: int, kind: int = 1) -> list[dict]:
    return [{"avatar": f"av{index}", "title": f"形象{index}", "kind": kind}
            for index in range(start, start + count)]


def test_列表分页并且没有白名单时取前五条(tmp_path):
    recorder = Recorder(_json({"code": 0, "data": _rows(1, 20)}),
                        _json({"code": 0, "data": _rows(21, 3)}))
    avatars = _client(recorder).list_own_avatars()

    assert [item.avatar for item in avatars] == ["av1", "av2", "av3", "av4", "av5"]
    assert avatars[0].to_dict() == {"avatar": "av1", "title": "形象1", "kind": 1}
    assert len(recorder.calls) == 2
    assert recorder.calls[0].url == LIST_URL + "?page=1&size=20&kind=1"
    assert recorder.calls[1].url == LIST_URL + "?page=2&size=20&kind=1"


def test_白名单命中时只返回命中的形象():
    page1 = _rows(1, 20)
    page2 = [{"avatar": "av_old", "title": "示例老师乙测试-旧", "kind": 1},
             {"avatar": "av_wei", "title": "示例老师甲测试", "kind": 1}]
    recorder = Recorder(_json({"code": 0, "data": page1}),
                        _json({"code": 0, "data": page2}))
    avatars = _client(recorder).list_own_avatars()

    # 标题要精确匹配："示例老师乙测试-旧" 不算命中。
    assert [(item.avatar, item.title) for item in avatars] == [("av_wei", "示例老师甲测试")]
    assert len(recorder.calls) == 2


def test_两个白名单都找到就停止翻页():
    page1 = _rows(1, 19) + [{"avatar": "av_yang", "title": "示例老师乙测试", "kind": 1}]
    page2 = _rows(21, 19) + [{"avatar": "av_wei", "title": "示例老师甲测试", "kind": 1}]
    recorder = Recorder(_json({"code": 0, "data": page1}),
                        _json({"code": 0, "data": page2}))
    avatars = _client(recorder).list_own_avatars()

    assert [item.avatar for item in avatars] == ["av_yang", "av_wei"]
    assert len(recorder.calls) == 2


def test_列表去重且保持接口返回顺序():
    page1 = _rows(1, 19) + [{"avatar": "av5", "title": "重复形象", "kind": 1}]
    page2 = _rows(21, 2)
    recorder = Recorder(_json({"code": 0, "data": page1}),
                        _json({"code": 0, "data": page2}))
    avatars = _client(recorder).list_own_avatars()

    ids = [item.avatar for item in avatars]
    assert ids == ["av1", "av2", "av3", "av4", "av5"]
    assert len(set(ids)) == len(ids)


def test_未命名形象用飞影分组名显示():
    avatar = hifly._avatar_of({"avatar": "av_x", "title": "未命名",
                               "group_title": "未命名5QpV", "kind": 1})
    assert avatar is not None
    assert avatar.display_title == "未命名5QpV"
    assert avatar.to_dict() == {"avatar": "av_x", "title": "未命名5QpV", "kind": 1}


def test_有名字的形象保留原标题():
    avatar = hifly._avatar_of({"avatar": "av_y", "title": "示例老师甲红色室内-视频素材1",
                               "group_title": "示例老师甲红色室内", "kind": 1})
    assert avatar is not None
    assert avatar.to_dict()["title"] == "示例老师甲红色室内-视频素材1"


def test_用户点名的选择列表不包含已删形象():
    assert "8YR6cNpQObk2MWpw2PJlOg" not in hifly.AVATAR_PICK_IDS
    for avatar_id in ("GOpeSo2fcTVukoRLqatOpg", "CQpZ7BO2oAPq_t3fwdxUTQ",
                      "x_psvKLdZPZvEQDDt3OpZA", "RIAucRsa6KgQPID5-2pjKw",
                      "XfCLDDTpFzxZbWz5fH5qUg", "lg8zGFG4zkHOZJxzF085ng",
                      "wi5x3HRdlx4Aqg32utiZGA", "m8MiVfaSQSCHeoMRjj7ncQ",
                      "CPdMV9ojcjg-QFBBCJFHMQ", "kBkSnOrUs-BmhUkLQx3CPg"):
        assert avatar_id in hifly.AVATAR_PICK_IDS


def test_提交音频驱动任务带上必要参数():
    recorder = Recorder(_json({"code": 0, "task_id": "task_1"}))
    task_id = _client(recorder).create_by_audio("file_1", "av_1", "我的成片", aigc_flag=2)

    assert task_id == "task_1"
    call = recorder.calls[0]
    assert call.method == "POST"
    assert call.url == BASE + "/api/v2/hifly/video/create_by_audio"
    assert call.headers["authorization"] == "Bearer test-key"
    assert call.json() == {"file_id": "file_1", "avatar": "av_1",
                           "title": "我的成片", "aigc_flag": 2}


def test_提交前拦住空的形象和音频():
    client = _client(Recorder())
    with pytest.raises(hifly.HiFlyError, match="还没选飞影数字人形象"):
        client.create_by_audio("file_1", "", "我的成片")
    with pytest.raises(hifly.HiFlyError, match="还没把音频传到飞影"):
        client.create_by_audio("", "av_1", "我的成片")


def test_飞影业务错误码变成剪辑师看得懂的话():
    recorder = Recorder(_json({"code": 1002, "message": "积分不足"}))
    with pytest.raises(hifly.HiFlyError, match="飞影积分不够"):
        _client(recorder).create_by_audio("file_1", "av_1", "我的成片")


def test_401提示检查key且不泄露key():
    recorder = Recorder(urllib.error.HTTPError(BASE + "/x", 401, "Unauthorized", {}, None))
    with pytest.raises(hifly.HiFlyError) as info:
        _client(recorder, key="SECRET-KEY-123").list_own_avatars()

    assert "飞影 key 不对" in str(info.value)
    assert "SECRET-KEY-123" not in str(info.value)


def test_5xx提示稍后再试():
    recorder = Recorder(urllib.error.HTTPError(BASE + "/x", 502, "Bad Gateway", {}, None))
    with pytest.raises(hifly.HiFlyError, match="飞影服务出错"):
        _client(recorder).list_own_avatars()


def test_连不上或超时都给中文提示():
    offline = Recorder(urllib.error.URLError(OSError("getaddrinfo failed")))
    with pytest.raises(hifly.HiFlyError, match="连不上飞影服务"):
        _client(offline).list_own_avatars()

    timeout = Recorder(urllib.error.URLError(TimeoutError("timed out")))
    with pytest.raises(hifly.HiFlyError, match="没响应"):
        _client(timeout).list_own_avatars()


def test_网关返回网页时给中文错误():
    recorder = Recorder(FakeResponse(b"<html>502 Bad Gateway</html>"))
    with pytest.raises(hifly.HiFlyError, match="不是 JSON"):
        _client(recorder).list_own_avatars()


def test_查询任务完成拿到临时地址和时长():
    recorder = Recorder(_json({"code": 0, "status": 3, "duration": 45,
                               "video_Url": "https://v.example/1.mp4?token=x",
                               "message": ""}))
    state = _client(recorder).get_task("task_1")

    assert state.status == hifly.STATUS_DONE
    assert state.status_text == "已完成"
    assert state.done is True
    assert state.failed is False
    assert state.video_url == "https://v.example/1.mp4?token=x"
    assert state.duration == 45
    assert state.to_dict()["status_text"] == "已完成"
    assert recorder.calls[0].url == BASE + "/api/v2/hifly/video/task?task_id=task_1"


def test_查询任务失败带原因并且没有时长():
    recorder = Recorder(_json({"code": 0, "status": 4, "message": "合成失败：音频损坏"}))
    state = _client(recorder).get_task("task_2")

    assert state.failed is True
    assert state.done is False
    assert state.message == "合成失败：音频损坏"
    assert state.duration is None
    assert state.video_url == ""


def test_任务返回里没有status就报错():
    recorder = Recorder(_json({"code": 0, "video_Url": "https://v.example/1.mp4"}))
    with pytest.raises(hifly.HiFlyError, match="没有作品状态"):
        _client(recorder).get_task("task_3")


def test_上传音频先要地址再PUT且这一跳不带Bearer(tmp_path):
    recorder = Recorder(
        _json({"code": 0, "upload_url": "https://upload.example/a.mp3?sig=1",
               "content_type": "audio/mpeg", "file_id": "file_9"}),
        FakeResponse(b""))
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"audio-bytes")
    file_id = _client(recorder).upload_file(audio)

    assert file_id == "file_9"
    assert recorder.calls[0].json() == {"file_extension": "mp3"}
    put = recorder.calls[1]
    assert put.method == "PUT"
    assert put.url == "https://upload.example/a.mp3?sig=1"
    assert put.body == b"audio-bytes"
    assert put.headers["content-type"] == "audio/mpeg"
    assert "authorization" not in put.headers


def test_上传不存在的文件直接报错(tmp_path):
    with pytest.raises(hifly.HiFlyError, match="要上传的文件不存在"):
        _client(Recorder()).upload_file(tmp_path / "nope.mp3")


def test_下载成片流式写文件并清掉part(tmp_path):
    recorder = Recorder(FakeResponse(chunks=[b"abc", b"def", b""]))
    target = tmp_path / "片名.mp4"
    result = _client(recorder).download_video("https://v.example/1.mp4?token=x", target)

    assert result == target
    assert target.read_bytes() == b"abcdef"
    assert not (tmp_path / "片名.mp4.part").exists()
    assert "authorization" not in recorder.calls[0].headers


def test_下载失败不留半截文件(tmp_path):
    recorder = Recorder(urllib.error.URLError("network down"))
    target = tmp_path / "out" / "片名.mp4"
    with pytest.raises(hifly.HiFlyError, match="下载飞影成片"):
        _client(recorder).download_video("https://v.example/1.mp4", target)

    assert not target.exists()
    assert not (tmp_path / "out" / "片名.mp4.part").exists()


def test_下载读到一半断网不留半截文件(tmp_path):
    recorder = Recorder(FakeResponse(chunks=[b"abc", http.client.IncompleteRead(b"")]))
    target = tmp_path / "片名.mp4"
    with pytest.raises(hifly.HiFlyError, match="下载飞影成片"):
        _client(recorder).download_video("https://v.example/1.mp4", target)

    assert not target.exists()
    assert not (tmp_path / "片名.mp4.part").exists()


def test_没配key时提示去设置页():
    with pytest.raises(hifly.HiFlyError, match="还没配置飞影 API key"):
        _client(Recorder(), key="").list_own_avatars()


def test_默认走统一出口可以被打桩(monkeypatch):
    seen = []

    def fake_urlopen(request, timeout=None):
        seen.append(request.full_url)
        return _json({"code": 0, "data": []})

    monkeypatch.setattr(hifly, "open_url", fake_urlopen)
    assert hifly.HiFlyClient(api_key="k").list_own_avatars() == []
    assert seen == [LIST_URL + "?page=1&size=20&kind=1"]
