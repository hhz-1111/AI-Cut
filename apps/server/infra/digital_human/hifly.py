"""飞影数字人 API 客户端：只做 HTTP 往返，不含业务判断。"""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..http_client import open_url
from .hifly_voice import Voice, voice_of

DEFAULT_BASE_URL = "https://hfw-api.hifly.cc"
DEFAULT_TIMEOUT_SEC = 60.0

AVATAR_PATH = "/api/v2/hifly/avatar/list"
VOICE_PATH = "/api/v2/hifly/voice/list"
UPLOAD_URL_PATH = "/api/v2/hifly/tool/create_upload_url"
CREATE_AUDIO_PATH = "/api/v2/hifly/video/create_by_audio"
CREATE_TTS_PATH = "/api/v2/hifly/video/create_by_tts"
TASK_PATH = "/api/v2/hifly/video/task"

#: 只列自己的数字人。飞影的 kind 不传默认是 2（公共形象），必须显式传 1。
OWN_AVATAR_KIND = 1
AVATAR_PAGE_SIZE = 20
#: 声音列表 size 最大 300；一次拿满，少翻页。
VOICE_PAGE_SIZE = 300
#: 列表没有 total，只能按"不到一页就停"翻页；这个上限防止接口异常时死循环。
AVATAR_MAX_PAGES = 20
#: 测试期只认这两位同事的形象。飞影列表没有日期，认不出新旧，只能按标题点名。
AVATAR_WHITELIST = ("示例老师乙测试", "示例老师甲测试")
#: 用户选定的形象顺序（按飞影 avatar 标识，不按名字）。
#: 2026-11-23：用户点名新增；未命名形象用 group_title 才能在页面上区分。
AVATAR_PICK_IDS = (
    # 用户点名新增（按用户给的顺序）
    "GOpeSo2fcTVukoRLqatOpg",   # 未命名5QpV
    "CQpZ7BO2oAPq_t3fwdxUTQ",   # 未命名7MZY
    "x_psvKLdZPZvEQDDt3OpZA",   # 213123213122ss
    "RIAucRsa6KgQPID5-2pjKw",   # 未命名8Rdp
    "XfCLDDTpFzxZbWz5fH5qUg",   # 未命名F8oG
    "lg8zGFG4zkHOZJxzF085ng",   # 示例老师乙
    "wi5x3HRdlx4Aqg32utiZGA",   # 示例老师乙  那抓（用户简称“那抓”）
    "m8MiVfaSQSCHeoMRjj7ncQ",   # 未命名OfXB
    "CPdMV9ojcjg-QFBBCJFHMQ",   # 示例老师甲绿衣服
    "kBkSnOrUs-BmhUkLQx3CPg",   # 示例老师甲红色室内-视频素材1
    # 之前列表保留（32132131 已按用户要求移出/隐藏）
    "Ss1-A37VNjjCqMi6asQvGA",   # 示例老师乙测试
    "oe4BJEmuIPB5kNJBLRTm6Q",   # 示例老师甲长袖衣服-视频素材1
    "SMNCd5W99P10lZfGM8TjPg",   # 未命名rOGj
    "9g3dHSUa-wsWHTeLg5uJ8Q",   # 156+46234895-视频素材1
)
#: 用户要求从选择列表隐藏的形象；只隐藏，不删飞影账号里的数字人。
AVATAR_HIDDEN_IDS = ("QPTjmH1JlAh1uLijE8IBdQ", "8YR6cNpQObk2MWpw2PJlOg")
AVATAR_FALLBACK_LIMIT = 5

STATUS_WAITING = 1
STATUS_PROCESSING = 2
STATUS_DONE = 3
STATUS_FAILED = 4
STATUS_TEXT = {
    STATUS_WAITING: "排队中",
    STATUS_PROCESSING: "生成中",
    STATUS_DONE: "已完成",
    STATUS_FAILED: "失败",
}

DOWNLOAD_CHUNK = 1 << 20
_OCTET_STREAM = "application/octet-stream"

#: 飞影业务错误码 → 剪辑师看得懂的话（见官方文档"错误码"）。
_CODE_HINTS = {
    11: "提交的参数不对",
    14: "飞影找不到这个资源",
    1001: "飞影那边同时在生成的视频太多了，等一条生成完再提交",
    1002: "飞影积分不够了，去飞影后台充积分",
    1005: "这项能力要开通飞影会员",
    1006: "飞影会员等级不够，这项能力用不了",
    1009: "飞影的高保真声音已售罄",
    1011: "飞影判定声音和名人太像，换个声音",
    1013: "飞影可克隆的声音数量到上限了",
    1015: "飞影可提交的作品数量到上限了，删几条旧作品或等一会再提交",
    2003: "飞影 token 无效，重新在个人中心→API 明细复制",
    2011: "文件大小超过飞影的限制",
    2012: "飞影不支持这个文件格式",
    2013: "飞影读不到音频文件，重新上传一次",
    2014: "飞影读不到视频文件，重新上传一次",
    2015: "飞影数字人克隆失败",
    2016: "飞影读不到图片文件，重新上传一次",
}

_AVATAR_MSG = "飞影形象列表拉取失败"
_UPLOAD_URL_MSG = "获取飞影上传地址失败"
_UPLOAD_MSG = "上传音频到飞影失败"
_CREATE_MSG = "提交飞影数字人视频任务失败"
_TASK_MSG = "查飞影成片状态失败"
_DOWNLOAD_MSG = "下载飞影成片失败"


class HiFlyError(RuntimeError):
    """飞影这边出错。消息直接给剪辑师看，不往外吐 key。"""


@dataclass(frozen=True)
class Avatar:
    """飞影列表里的一条数字人形象。group_title 是飞影网页里的分组名。"""

    avatar: str
    title: str
    kind: int | None = None
    group_title: str = ""

    @property
    def display_title(self) -> str:
        """页面上显示的名称：正常的 title 优先；飞影默认的「未命名」改用分组名。

        同一账号里可能有很多「未命名」，只显示 title 会全部重名；分组名
        `未命名5QpV` 才是用户在飞影网页里看到的那个标识。
        """
        title = str(self.title or "").strip()
        group = str(self.group_title or "").strip()
        if title in ("", "未命名", "未命名形象"):
            return group or title or "未命名形象"
        return title

    def to_dict(self) -> dict:
        return {"avatar": self.avatar, "title": self.display_title, "kind": self.kind}


@dataclass(frozen=True)
class UploadTarget:
    """预签名上传地址，PUT 完就得到 file_id。"""

    upload_url: str
    content_type: str
    file_id: str


@dataclass(frozen=True)
class TaskState:
    """一次成片任务的状态。video_url 是临时地址，拿到就要转存。"""

    status: int
    video_url: str = ""
    duration: int | None = None
    message: str = ""

    @property
    def status_text(self) -> str:
        return STATUS_TEXT.get(self.status, "未知状态")

    @property
    def done(self) -> bool:
        return self.status == STATUS_DONE

    @property
    def failed(self) -> bool:
        return self.status == STATUS_FAILED

    def to_dict(self) -> dict:
        return {"status": self.status, "status_text": self.status_text,
                "video_url": self.video_url, "duration": self.duration,
                "message": self.message}


class HiFlyClient:
    """飞影数字人 API 的最小封装。api_key 从设置页（HIFLY_API_KEY）来。"""

    def __init__(self, api_key: str = "", base_url: str = DEFAULT_BASE_URL,
                 timeout_sec: float = DEFAULT_TIMEOUT_SEC, opener=None) -> None:
        self.api_key = str(api_key or "").strip()
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout_sec = float(timeout_sec or DEFAULT_TIMEOUT_SEC)
        #: opener(request, timeout=...) 返回可当上下文管理器用的响应；测试注入假的。
        self._opener = opener

    def list_own_avatars(self) -> list[Avatar]:
        """自己账号下的形象。优先按用户选定的标识和顺序给，找不到再走旧兜底。"""
        avatars = [avatar for avatar in self._collect_avatars()
                   if avatar.avatar not in AVATAR_HIDDEN_IDS]
        by_id = {avatar.avatar: avatar for avatar in avatars}
        picked = [by_id[avatar_id] for avatar_id in AVATAR_PICK_IDS
                  if avatar_id in by_id]
        if picked:
            return picked
        hits = [avatar for avatar in avatars if avatar.title.strip() in AVATAR_WHITELIST]
        return hits or avatars[:AVATAR_FALLBACK_LIMIT]

    def list_own_voices(self) -> list[Voice]:
        """自己克隆的声音，kind=1；没有试听地址，界面只做名称列表。"""
        query = {"page": 1, "size": VOICE_PAGE_SIZE, "kind": 1}
        data = self._request("GET", VOICE_PATH, what="飞影声音列表拉取失败",
                             query=query)
        rows = data.get("data")
        if not isinstance(rows, list):
            raise HiFlyError("飞影声音列表返回里没有 data，接口可能变了")
        return [voice_of(row) for row in rows if isinstance(row, dict)]

    def create_upload_url(self, extension: str) -> UploadTarget:
        """先要一个预签名上传地址。"""
        ext = str(extension or "").strip().lstrip(".").lower()
        if not ext:
            raise HiFlyError("上传前先确认文件后缀（比如 mp3）")
        data = self._request("POST", UPLOAD_URL_PATH, what=_UPLOAD_URL_MSG,
                             body={"file_extension": ext}, allow_missing_code=True)
        return UploadTarget(upload_url=_field(data, "upload_url", _UPLOAD_URL_MSG),
                            content_type=str(data.get("content_type") or ""),
                            file_id=_field(data, "file_id", _UPLOAD_URL_MSG))

    def upload_file(self, path) -> str:
        """把本地音频 PUT 到预签名地址，返回 file_id。

        先要地址再上传（官方文档"上传文件"两步）。上传地址已自带签名，
        带 Authorization 反而可能被对象存储拒绝，所以这一跳不传 Bearer。
        音频一般几 MB，整块读进内存比给 urllib 做分块简单可靠。
        """
        path = Path(path)
        if not path.is_file():
            raise HiFlyError(f"要上传的文件不存在：{path}")
        target = self.create_upload_url(path.suffix)
        request = urllib.request.Request(
            target.upload_url, data=path.read_bytes(), method="PUT",
            headers={"Content-Type": target.content_type or _OCTET_STREAM})
        with self._open(request, _UPLOAD_MSG) as response:
            response.read()
        return target.file_id

    def create_by_audio(self, file_id: str, avatar: str, title: str,
                        aigc_flag: int = 0) -> str:
        """音频驱动成片，返回 task_id。模型不可选（接口没有这个参数）。"""
        _require(file_id, "还没把音频传到飞影（file_id 是空的）")
        _require(avatar, "还没选飞影数字人形象（avatar 是空的）")
        body = {"file_id": file_id, "avatar": avatar, "title": title,
                "aigc_flag": int(aigc_flag)}
        data = self._request("POST", CREATE_AUDIO_PATH, what=_CREATE_MSG, body=body)
        return _field(data, "task_id", _CREATE_MSG)

    def create_by_tts(self, text: str, avatar: str, voice: str, title: str,
                      aigc_flag: int = 0, st_show: int = 0) -> str:
        """飞影自带音色直出；字幕由 Cut 后期加，所以 st_show 默认关。"""
        _require(text, "文案是空的")
        _require(avatar, "还没选飞影数字人形象（avatar 是空的）")
        _require(voice, "还没选飞影音色（voice 是空的）")
        body = {"text": text, "avatar": avatar, "voice": voice, "title": title,
                "aigc_flag": int(aigc_flag), "st_show": int(st_show)}
        data = self._request("POST", CREATE_TTS_PATH, what=_CREATE_MSG, body=body)
        return _field(data, "task_id", _CREATE_MSG)

    def get_task(self, task_id: str) -> TaskState:
        """查任务状态。1 等待 / 2 处理中 / 3 完成 / 4 失败。"""
        data = self._request("GET", TASK_PATH, what=_TASK_MSG,
                             query={"task_id": str(task_id)})
        status = _int_or_none(data.get("status"))
        if status is None:
            raise HiFlyError(f"{_TASK_MSG}：返回里没有作品状态，接口可能变了")
        return TaskState(status=status,
                         video_url=str(data.get("video_Url") or ""),
                         duration=_int_or_none(data.get("duration")),
                         message=str(data.get("message") or ""))

    def download_video(self, url: str, target) -> Path:
        """流式下载成片。先写 .part 再改名，断了不会留半截文件。"""
        target = Path(target)
        temp = target.with_name(target.name + ".part")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self._stream_to(url, temp)
            os.replace(temp, target)
        except HiFlyError:
            temp.unlink(missing_ok=True)
            raise
        except OSError as exc:
            temp.unlink(missing_ok=True)
            raise HiFlyError(f"{_DOWNLOAD_MSG}：{exc}") from exc
        return target

    def _collect_avatars(self) -> list[Avatar]:
        found: list[Avatar] = []
        seen: set[str] = set()
        for page in range(1, AVATAR_MAX_PAGES + 1):
            query = {"page": page, "size": AVATAR_PAGE_SIZE, "kind": OWN_AVATAR_KIND}
            data = self._request("GET", AVATAR_PATH, what=_AVATAR_MSG, query=query)
            avatars = _avatars_of(data)
            _extend_unique(found, seen, avatars)
            if len(avatars) < AVATAR_PAGE_SIZE or _all_whitelisted(found):
                return found
        return found

    def _request(self, method: str, path: str, *, what: str,
                 body: dict | None = None, query: dict | None = None,
                 allow_missing_code: bool = False) -> dict:
        request = self._build_request(method, path, body, query)
        with self._open(request, what) as response:
            data = _read_json(response.read(), what)
        _raise_for_code(data, what, allow_missing=allow_missing_code)
        return data

    def _build_request(self, method: str, path: str, body: dict | None,
                       query: dict | None) -> urllib.request.Request:
        url = self.base_url + path
        if query:
            url = f"{url}?{urllib.parse.urlencode(query)}"
        raw = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        return urllib.request.Request(url, data=raw, method=method, headers=self._headers())

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise HiFlyError("还没配置飞影 API key：去飞影个人中心→API 明细复制，"
                             "填到设置页的飞影 key 里")
        return {"Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"}

    def _open(self, request: urllib.request.Request, what: str):
        try:
            if self._opener is not None:
                return self._opener(request, timeout=self.timeout_sec)
            return open_url(request, self.timeout_sec)
        except urllib.error.HTTPError as exc:
            raise HiFlyError(_http_message(what, exc)) from exc
        except urllib.error.URLError as exc:
            raise HiFlyError(_network_message(what, exc)) from exc
        except TimeoutError as exc:
            raise HiFlyError(f"{what}：飞影服务 {self.timeout_sec:g} 秒没响应，"
                             "稍后再试或调大超时") from exc

    def _stream_to(self, url: str, temp: Path) -> None:
        # 预签名地址自带凭证，这跳同样不带 Bearer。
        request = urllib.request.Request(url, method="GET")
        try:
            with self._open(request, _DOWNLOAD_MSG) as response, open(temp, "wb") as handle:
                _pump(response, handle)
        except (OSError, http.client.HTTPException) as exc:
            raise HiFlyError(f"{_DOWNLOAD_MSG}：{exc}") from exc


def _avatars_of(data: dict) -> list[Avatar]:
    rows = data.get("data")
    if not isinstance(rows, list):
        raise HiFlyError(f"{_AVATAR_MSG}：返回里没有 data 列表，接口可能变了")
    avatars = [_avatar_of(row) for row in rows]
    return [avatar for avatar in avatars if avatar is not None]


def _avatar_of(row) -> Avatar | None:
    if not isinstance(row, dict) or not str(row.get("avatar") or "").strip():
        return None
    kind = row.get("kind")
    return Avatar(avatar=str(row["avatar"]),
                  title=str(row.get("title") or ""),
                  group_title=str(row.get("group_title") or ""),
                  kind=kind if isinstance(kind, int) and not isinstance(kind, bool) else None)


def _extend_unique(found: list[Avatar], seen: set[str], avatars: list[Avatar]) -> None:
    for avatar in avatars:
        if avatar.avatar not in seen:
            seen.add(avatar.avatar)
            found.append(avatar)


def _all_whitelisted(found: list[Avatar]) -> bool:
    titles = {avatar.title.strip() for avatar in found}
    return all(name in titles for name in AVATAR_WHITELIST)


def _read_json(raw: bytes, what: str) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HiFlyError(f"{what}：飞影返回的不是 JSON，可能碰上网关故障（{exc}）") from exc
    if not isinstance(data, dict):
        raise HiFlyError(f"{what}：飞影返回的 JSON 结构不对，接口可能变了")
    return data


def _raise_for_code(data: dict, what: str, allow_missing: bool = False) -> None:
    code = _int_or_none(data.get("code"))
    if code == 0:
        return
    if code is None:
        # 上传地址接口的响应本来就没有 code（官方示例只有 upload_url/file_id）。
        if allow_missing:
            return
        raise HiFlyError(f"{what}：飞影返回里没有 code，接口可能变了")
    message = str(data.get("message") or "").strip()
    hint = _CODE_HINTS.get(code, "")
    detail = f"{hint}（飞影原话：{message}）" if hint and message else (hint or message
                                                                      or f"错误码 {code}")
    raise HiFlyError(f"{what}：{detail}")


def _http_message(what: str, exc: urllib.error.HTTPError) -> str:
    # 只带状态码，不带 URL：URL 里可能有签名/任务 id。
    if exc.code in (401, 403):
        return f"{what}：飞影 key 不对或没有权限（HTTP {exc.code}），检查设置页的飞影 key"
    if exc.code == 429:
        return f"{what}：飞影限流了（HTTP 429），等一会再试"
    if exc.code >= 500:
        return f"{what}：飞影服务出错了（HTTP {exc.code}），稍后再试"
    return f"{what}：飞影返回 HTTP {exc.code}"


def _network_message(what: str, exc: urllib.error.URLError) -> str:
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, TimeoutError):
        return f"{what}：飞影服务没响应（超时），稍后再试或调大超时"
    return f"{what}：连不上飞影服务（{reason}），检查网络"


def _field(data: dict, name: str, what: str) -> str:
    value = str(data.get(name) or "").strip()
    if not value:
        raise HiFlyError(f"{what}：返回里没有 {name}，接口可能变了")
    return value


def _require(value, message: str) -> None:
    if not str(value or "").strip():
        raise HiFlyError(message)


def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _pump(response, handle) -> None:
    while True:
        chunk = response.read(DOWNLOAD_CHUNK)
        if not chunk:
            return
        handle.write(chunk)
