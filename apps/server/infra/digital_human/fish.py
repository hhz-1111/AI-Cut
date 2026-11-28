"""Fish Audio 的 HTTP 客户端：列音色、下试听样本、文本合成语音。

只做 HTTP：谁去轮询、谁落盘、谁校验 2 分钟都不在这里。
用标准库 urllib（项目规矩：加依赖前先问）；opener 可以注入，单测不真发网络。
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

DEFAULT_BASE_URL = "https://api.fish.audio"
#: 免费开发者档；同时写进 TTS 的 `model` header（Fish 文档要求 header 里带模型名）。
DEFAULT_TTS_MODEL = "s2.1-pro-free"
#: Fish 的 page_size 上限就是 100，一次拿满少翻几页。
VOICE_PAGE_SIZE = 100
#: 防御服务端 has_more 一直 true：最多翻这么多页就停，别死循环。
MAX_PAGES = 100
REQUEST_TIMEOUT_SEC = 30.0
TTS_TIMEOUT_SEC = 90.0
SAMPLE_RATE = 44100
MP3_BITRATE = 128
LANGUAGE = "zh-CN"


class FishError(RuntimeError):
    """Fish 调用失败。消息直接给人看：中文，且不包含 key。"""


@dataclass(frozen=True)
class FishVoice:
    """本账号下的一个音色（列表接口只查 self=true）。"""

    id: str
    title: str
    state: str = ""
    languages: tuple[str, ...] = ()
    #: 试听样本地址；新建的音色可能还没有样本。
    samples: tuple[str, ...] = ()
    created_at: str = ""

    @property
    def sample_url(self) -> str:
        return self.samples[0] if self.samples else ""

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "state": self.state,
                "languages": list(self.languages), "samples": list(self.samples),
                "created_at": self.created_at}


class FishClient:
    """Fish Audio API 的窄客户端。代理只作用于自己这个 opener，不动全局。"""

    def __init__(self, api_key: str, proxy: str = "", *,
                 base_url: str = DEFAULT_BASE_URL,
                 timeout: float = REQUEST_TIMEOUT_SEC, opener=None) -> None:
        self.api_key = str(api_key or "")
        self.proxy = str(proxy or "")
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout or REQUEST_TIMEOUT_SEC)
        self._opener = opener

    def list_voices(self) -> list[FishVoice]:
        """本账号自己的音色，按创建时间倒序分页取完。"""
        voices: list[FishVoice] = []
        page = 1
        while page <= MAX_PAGES:
            rows, has_more = self._voice_page(page)
            voices += [_voice_of(row) for row in rows]
            if not has_more or not rows:
                break
            page += 1
        return voices

    def fetch_sample(self, url: str, timeout: float | None = None) -> bytes:
        """下载一行试听样本。

        样本地址在 Fish 的 CDN 上，**不带 Authorization**：key 只发给 api.fish.audio，
        不能顺手泄露给第三方域名。
        """
        target = str(url or "").strip()
        if not target:
            raise FishError("这个音色没有试听样本，换一个音色或先去 Fish 网站生成样本")
        request = urllib.request.Request(target, method="GET")
        return self._open(request, _timeout(timeout, self.timeout))

    def synthesize(self, text: str, voice_id: str, speed: float = 1.0,
                   volume: float = 0.0, model: str = DEFAULT_TTS_MODEL,
                   timeout: float = TTS_TIMEOUT_SEC) -> bytes:
        """一段文案 → mp3 字节。参数按 Fish `POST /v1/tts` 的 JSON 接口。"""
        content = str(text or "").strip()
        if not content:
            raise FishError("要合成的文案是空的，先填文案")
        voice = str(voice_id or "").strip()
        if not voice:
            raise FishError("还没选音色（reference_id 是空的）")
        body = json.dumps(_tts_payload(content, voice, speed, volume),
                          ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/v1/tts", data=body, method="POST",
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json",
                     "model": str(model or DEFAULT_TTS_MODEL)})
        return self._open(request, _timeout(timeout, TTS_TIMEOUT_SEC))

    def _voice_page(self, page_number: int) -> tuple[list[dict], bool]:
        query = {"self": "true", "page_size": str(VOICE_PAGE_SIZE),
                 "page_number": str(page_number), "sort_by": "created_at"}
        request = urllib.request.Request(
            _url(self.base_url, "/model", query), method="GET",
            headers={"Authorization": f"Bearer {self.api_key}"})
        data = _json_of(self._open(request, self.timeout), "取音色列表")
        items = data.get("items")
        if not isinstance(items, list):
            raise FishError("Fish 音色列表返回里没有 items，接口可能变了")
        rows = [row for row in items if isinstance(row, dict)]
        return rows, bool(data.get("has_more"))

    def _open(self, request: urllib.request.Request, timeout: float) -> bytes:
        """发一次请求并读回字节；每次按当前代理新建 opener（用户可能中途开关 VPN）。"""
        try:
            opener = self._opener or _build_opener(self.proxy)
            return _read_response(opener.open(request, timeout=timeout))
        except urllib.error.HTTPError as exc:
            raise FishError(_http_message(exc)) from exc
        except urllib.error.URLError as exc:
            raise FishError(_network_message(exc, self.proxy)) from exc
        except TimeoutError as exc:
            raise FishError(_timeout_message(timeout, self.proxy)) from exc


def _build_opener(proxy: str):
    """代理只作用于本客户端：显式构造 ProxyHandler，不碰全局 opener。"""
    if not proxy:
        return urllib.request.build_opener()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}))


def _read_response(response) -> bytes:
    with response as opened:
        return opened.read()


def _url(base_url: str, path: str, query: dict | None = None) -> str:
    url = f"{str(base_url).rstrip('/')}{path}"
    if not query:
        return url
    return f"{url}?{urllib.parse.urlencode(query)}"


def _json_of(raw: bytes, action: str) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FishError(f"Fish {action}返回的不是 JSON（接口地址可能配错了）：{exc}") from exc
    if not isinstance(data, dict):
        raise FishError(f"Fish {action}返回的结构不对（期望对象，收到 {type(data).__name__}）")
    return data


def _voice_of(row: dict) -> FishVoice:
    return FishVoice(
        id=str(row.get("_id") or ""),
        title=str(row.get("title") or "").strip(),
        state=str(row.get("state") or ""),
        languages=tuple(str(item) for item in row.get("languages") or ()),
        samples=_sample_urls(row.get("samples")),
        created_at=str(row.get("created_at") or ""),
    )


def _sample_urls(raw) -> tuple[str, ...]:
    """samples 里每条的 audio 是样本地址；老数据里也可能直接放字符串。"""
    urls: list[str] = []
    for item in raw or ():
        url = item.get("audio") if isinstance(item, dict) else item
        if str(url or "").strip():
            urls.append(str(url).strip())
    return tuple(urls)


def _tts_payload(text: str, voice_id: str, speed: float, volume: float) -> dict:
    return {
        "text": text,
        "reference_id": voice_id,
        "format": "mp3",
        "sample_rate": SAMPLE_RATE,
        "mp3_bitrate": MP3_BITRATE,
        "normalize": True,
        "language": LANGUAGE,
        "prosody": {"speed": float(speed), "volume": float(volume),
                    "normalize_loudness": True},
    }


def _timeout(override: float | None, fallback: float) -> float:
    return float(override) if override else float(fallback)


def _http_message(exc: urllib.error.HTTPError) -> str:
    if exc.code in (401, 403):
        return (f"Fish 的 API key 无效或没权限（HTTP {exc.code}）。"
                f"检查 FISH_API_KEY 是否填对、有没有过期")
    if exc.code == 402:
        return ("Fish 余额不足（HTTP 402）。免费额度可能用完了，"
                "去官网看下余额或换一个 key")
    if exc.code == 429:
        return "Fish 限流了（HTTP 429），等几十秒再试"
    if exc.code >= 500:
        return f"Fish 服务出错了（HTTP {exc.code}），稍后再试"
    return f"Fish 返回 HTTP {exc.code}：{exc.reason}"


def _network_message(exc: urllib.error.URLError, proxy: str) -> str:
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, TimeoutError) or "timed out" in str(reason):
        return _timeout_message(0, proxy)
    hint = f"（本机代理：{proxy}）" if proxy else ""
    return f"连不上 Fish（{reason}）{hint}。检查网络，或确认 VPN/代理是否可用"


def _timeout_message(timeout: float, proxy: str) -> str:
    seconds = f" {timeout:g} 秒" if timeout else ""
    hint = "代理/VPN 不稳也会超时" if not proxy else f"检查代理 {proxy} 是否可用"
    return f"Fish{seconds}没响应（{hint}），稍后重试"
