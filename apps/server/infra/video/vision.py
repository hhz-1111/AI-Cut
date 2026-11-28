"""给多模态模型看几张图、问一句话。

空镜检测、素材画像、读口播文案要的是同一件事：
抽帧 → 编成 data URL → POST → 抠出正文。差别只在"问什么"和"图多大"，所以那两个是参数。

抽帧一律按**帧号**选，不按时间选 —— 时间会漂，帧号不会。
key 只从环境变量读（`MIMO_API_KEY`），绝不写进文件、绝不打进日志。
"""

import base64
import http.client
import json
import os
import random
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction

from ...domain.timeline.timecode import frame_to_sec, parse_fps
from .. import llm_presets
from ..http_client import open_url
from ..media import find_ffmpeg

ENV_KEY = "MIMO_API_KEY"
#: 网关/模型/超时都可以用环境变量覆盖：换模型做对比、或走中转网关时不用改代码。
#: 不设时保持原行为（直连小米、mimo-v2.6-pro、60 秒超时）。
BASE_URL = os.environ.get("MIMO_BASE_URL") or "https://api.xiaomimimo.com/v1/chat/completions"
#: 2026-11-05 按用户要求从 flash 换成 pro（判断更准）。模型名进检测/计划缓存 key，
#: 换模型会让旧缓存自然作废 —— 那是必须的，否则会拿小模型的答案当大模型的。
MODEL = os.environ.get("MIMO_MODEL") or "mimo-v2.6-pro"

#: 一次请求最多等多久。原来 120 秒，但正常一单 10~15 秒就回了；
#: 120 秒只会让卡住的请求白占着并发位置，一条片子拖上十分钟多半就是它。
TIMEOUT_SEC = float(os.environ.get("MIMO_TIMEOUT_SEC") or 60)

# 模型偶尔会把 token 全花在思考上、返回空正文，必须重试。
# 3 次是为了配合多 key 轮换：一次超时/限流换下一把 key，不要整单作废。
ATTEMPTS = 3
RETRY_BASE_SEC = 1.0
RETRY_MAX_SEC = 30.0
RETRY_JITTER = 0.3

#: 平台会限流（429）。检测和读字幕现在同时跑，两拨并发叠起来可能到 8 路，
#: 这里统一压到 6 路，超出的在本地排队，不要撞平台限流。换网关时可调小。
MAX_CONCURRENT = int(os.environ.get("MIMO_MAX_CONCURRENT") or 6)
#: 限流/网关抖动这些错误重试一次就好，重试完还不行才让任务失败。
TRANSIENT_HTTP = (429, 500, 502, 503, 504)
_LIMIT = threading.BoundedSemaphore(MAX_CONCURRENT)

# 一帧图默认发多大（缩图省钱；具体宽度按 provider 预设走，见 classify_width/ocr_width）。
FRAME_WIDTH = int(os.environ.get("MIMO_FRAME_WIDTH") or 480)

#: 并发抽帧开几个 ffmpeg。抽帧的时间几乎全花在等解码上，多开几个能把它叠起来；
#: 再开更多就是拿 CPU 换上下文，没有意义。
FRAME_WORKERS = 6

#: 当前模型服务（qwen/mimo）和它的 key。空 = 还没装配过，保持老的 MiMo 直连行为。
#: 7 个模块 import 了 MODEL 当默认参数（改不动它们），所以在请求层统一换 —— 见 _active_model。
_STATE: dict = {"provider": "", "stored_key": "", "keys": (), "cursor": 0}
_STATE_LOCK = threading.Lock()


def configure_provider(provider: str = "", stored_key: str = "",
                       keys: list[str] | None = None) -> None:
    """切当前模型服务。provider 空 = 退回未装配状态（脚本/测试用）。

    keys 是同一网关/同一模型的多把 key，请求层轮换；不传就只用 stored_key。
    """
    if not provider:
        _STATE.update(provider="", stored_key="", keys=(), cursor=0)
        return
    preset = llm_presets.preset_of(provider)
    primary = str(stored_key or "").strip()
    pool: list[str] = []
    for item in keys or ([primary] if primary else []):
        for part in llm_presets.split_keys(str(item)):
            if part not in pool:
                pool.append(part)
    with _STATE_LOCK:
        _STATE.update(provider=preset.id, stored_key=primary,
                      keys=tuple(pool), cursor=0)


def reset_provider() -> None:
    configure_provider()


def current_provider() -> str:
    return str(_STATE["provider"])


def current_api_keys() -> list[str]:
    """当前 provider 的所有 key（按配置顺序）；没装配时退回环境变量单 key。"""
    keys = list(_STATE["keys"])
    if keys:
        return keys
    fallback = os.environ.get(ENV_KEY, "").strip()
    return [fallback] if fallback else []


def current_api_key() -> str:
    """当前 provider 实际要用的主 key：环境变量优先，其次本机设置填的。"""
    keys = current_api_keys()
    if keys:
        return keys[0]
    preset = _preset()
    if preset is None:
        return ""
    return llm_presets.resolved_key(preset, str(_STATE["stored_key"]))


def current_model() -> str:
    """当前模型名。缓存 key 用它 —— 换 provider 旧缓存自然失效。"""
    preset = _preset()
    if preset is None:
        return MODEL
    if preset.id == llm_presets.DEFAULT_PROVIDER and not current_api_key():
        return MODEL  # 没配 key = 还没真的用起来：保持老默认，别动旧缓存 key
    return llm_presets.resolved_model(preset)


def current_base_url() -> str:
    preset = _preset()
    return BASE_URL if preset is None else llm_presets.resolved_base_url(preset)


def classify_width() -> int:
    """判类抽帧宽度（0 = 原尺寸）：provider 预设 + MIMO_CLASSIFY_WIDTH 覆盖。"""
    return llm_presets.effective_width(_preset(), "classify_width",
                                       "MIMO_CLASSIFY_WIDTH", 0)


def ocr_width() -> int:
    """OCR 抽帧宽度：provider 预设 + MIMO_OCR_FRAME_WIDTH 覆盖。"""
    return llm_presets.effective_width(_preset(), "ocr_width",
                                       "MIMO_OCR_FRAME_WIDTH", 480)


def _preset() -> llm_presets.Preset | None:
    return llm_presets.preset_of(str(_STATE["provider"])) if _STATE["provider"] else None


def _active_model(model: str) -> str:
    return current_model() if model == MODEL else model


def _active_extra_body() -> dict:
    preset = _preset()
    return {} if preset is None or current_model() == MODEL else llm_presets.extra_body(preset)


class VisionUnavailable(RuntimeError):
    """调不通模型。消息要说人话 —— 常见的是 key 没设、额度没了。"""


@dataclass(frozen=True)
class Reply:
    """模型的回答。带上 token 数是因为调一次要花钱，得能记账。"""

    text: str
    image_tokens: int = 0
    total_tokens: int = 0


def api_key(explicit: str | None = None) -> str:
    return (explicit or current_api_key()).strip()


def _key_candidates(preferred: str = "") -> list[str]:
    """这次请求按哪几把 key 轮换；显式传进来的非池内 key 保持单把（测试/临时）。"""
    pool = current_api_keys()
    preferred = str(preferred or "").strip()
    if not pool:
        return [preferred]
    if preferred and preferred not in pool:
        return [preferred]
    with _STATE_LOCK:
        start = int(_STATE["cursor"]) % len(pool)
        _STATE["cursor"] = start + 1
    return [pool[(start + offset) % len(pool)] for offset in range(len(pool))]


def _retry_delay(attempt: int, retry_after: str = "") -> float:
    """指数退避 + 随机抖动；网关给了 Retry-After 就用它兜底。"""
    try:
        hinted = float(retry_after) if retry_after else 0.0
    except ValueError:
        hinted = 0.0
    base = min(RETRY_MAX_SEC, RETRY_BASE_SEC * (2 ** max(0, attempt)))
    delay = max(base, hinted)
    # 只往上加抖动：Retry-After 是下限，往下抖会立刻再撞限流。
    return delay * (1.0 + random.uniform(0.0, RETRY_JITTER))


def extract_frame(video: str, frame: int, width: int = FRAME_WIDTH, fps=None) -> bytes:
    """抽一帧，等比缩到 width 宽。width <= 0 就是原始尺寸。

    给了 fps 就先走**输入侧快速 seek**：只从目标附近的关键帧开始解，
    不用把片头到这一帧全解一遍（实测老办法一帧 190~350ms）。
    查不到就退回按帧号过滤的老办法 —— 老办法一定能出图，只是慢。

    缩放是为了省钱：见 FRAME_WIDTH 那段。高度取 -2 让 ffmpeg 自己算成偶数，
    yuv420p 不接受奇数高。
    """
    if fps is not None:
        quick = _extract_seek(video, frame, width, fps)
        if quick is not None:
            return quick
    return _extract_scan(video, frame, width)


def extract_frames(video: str, frames: list[int], width: int = FRAME_WIDTH,
                   fps=None) -> list[bytes]:
    """并发抽一批帧，返回顺序跟传进来的 frames 一致。

    单帧失败抛 VisionUnavailable：少一帧的地方没法补，让调用方决定怎么兜。
    """
    if not frames:
        return []

    with ThreadPoolExecutor(max_workers=FRAME_WORKERS) as pool:
        return list(pool.map(
            lambda frame: extract_frame(video, frame, width=width, fps=fps), frames))


def _extract_seek(video: str, frame: int, width: int, fps) -> bytes | None:
    """输入侧 seek 抽帧。失败返回 None，交给老办法兜底。

    -ss 放在 -i 前面才是快速 seek（放后面是"边解边跳"，一点没省）。

    ⚠️ 偏移只留 **0.1 帧**，不能像原来那样减半帧：减半帧时 -ss 正好落在两帧
    时间戳中间，ffmpeg 的准确 seek 会吞掉目标帧、从**前一帧**开始输出。2026-11-14
    拿 1080x1920/30fps 的样片对顺序解码基准实测：减半帧 10 个边界帧有 5 个抽成了
    f-1；0.1 帧和 0 帧都是 46/46 全对。0.1 帧只是保险（别正好压在帧时间戳上），
    不会再跨到前一帧。
    """
    rate = parse_fps(fps)
    position = frame_to_sec(int(frame), rate) - Fraction(1, 10) / rate
    seconds = f"{max(float(position), 0.0):.6f}"
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-ss", seconds, "-i", str(video)]
    if width > 0:
        command += ["-vf", f"scale={width}:-2"]
    result = subprocess.run(command + _encode_args(), capture_output=True)
    if result.returncode != 0 or not result.stdout:
        return None
    return result.stdout


def _extract_scan(video: str, frame: int, width: int) -> bytes:
    """老办法：整段解码、按帧号筛。慢但一定准，快速 seek 出不来时用它。"""
    filters = [f"select=eq(n\\,{frame})"]
    if width > 0:
        filters.insert(0, f"scale={width}:-2")
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-i", str(video), "-vf", ",".join(filters)]
    result = subprocess.run(command + _encode_args(), capture_output=True)
    if result.returncode != 0 or not result.stdout:
        raise VisionUnavailable(f"第 {frame} 帧抽不出来（ffmpeg 报错）")
    return result.stdout


def _encode_args() -> list[str]:
    """输出成一张 JPEG，从管道吐出来。"""
    return ["-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"]


def ask_images(frames: list[bytes], prompt: str, *, key: str = "", model: str = MODEL,
               attempts: int = ATTEMPTS, max_tokens: int = 600,
               thinking: str = "") -> Reply:
    """把图连同问题发出去。网络层失败会重试；**返回空正文不重试**，交给调用方。

    thinking="disabled" 时关掉 MiMo 的深度思考：它默认开着，排空镜这种只回 JSON
    的调用会把 completion token 全花在 reasoning 上，content 反而为空。
    默认不传 = 请求体跟原来完全一样（智能换空镜的视觉检测/配镜不受影响）。
    当前 provider 不是 MiMo 时，MODEL/BASE_URL 在请求层被换掉（调用方不用改）。
    """
    model = _active_model(model)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content":
                      [{"type": "image_url", "image_url": {"url": data_url(frame)}}
                       for frame in frames]
                      + [{"type": "text", "text": prompt}]}],
        # 小米用 max_completion_tokens；网关上的 OpenAI 兼容模型多数只认 max_tokens。
        _token_field(model): max_tokens,
        # 判断类任务要稳，不要发散
        "temperature": 0.1,
    }
    payload.update(_active_extra_body())
    if thinking == "disabled" and _is_mimo(model):
        payload["thinking"] = {"type": "disabled"}
    extra = os.environ.get("MIMO_EXTRA_BODY")
    if extra:
        payload.update(json.loads(extra))
    body = _post_limited(payload, key or api_key(), attempts)
    message = body["choices"][0]["message"]
    usage = body.get("usage") or {}
    details = usage.get("prompt_tokens_details") or {}

    return Reply(
        text=(message.get("content") or "").strip(),
        image_tokens=int(details.get("image_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or 0),
    )


def ask_json(frames: list[bytes], prompt: str, *, check=None, key: str = "",
             model: str = MODEL, attempts: int = ATTEMPTS,
             max_tokens: int = 600, thinking: str = "") -> dict | None:
    """问一次、抠出 JSON，能用就返回。

    check 是"这个 JSON 认不认"的判断：像"字段必须落在某个集合里"这种校验属于调用方，
    这里只管"有没有拿到一份能用的 JSON"。模型时不时返回空正文或半截 JSON，所以要重试。
    """
    for attempt in range(attempts):
        reply = ask_images(frames, prompt, key=key, model=model,
                           max_tokens=max_tokens, thinking=thinking)
        data = parse_json(reply.text)
        if data is not None and (check is None or check(data)):
            return data
        if attempt < attempts - 1:
            time.sleep(_retry_delay(attempt))
    return None


def _is_mimo(model: str) -> bool:
    """小米自家的模型（thinking/max_completion_tokens 这些字段只对它发）。"""
    return str(model).lower().startswith("mimo")


def _token_field(model: str) -> str:
    return "max_completion_tokens" if _is_mimo(model) else "max_tokens"


def parse_json(raw: str) -> dict | None:
    """从回答里抠 JSON。模型经常裹一层说明、或者套个 ```json 的壳。"""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None


def data_url(image: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")


def _post_limited(payload: dict, key: str, attempts: int) -> dict:
    """在全局并发上限里发请求：检测和读字幕同时跑时不撞平台限流。"""
    with _LIMIT:
        return post(payload, key, attempts=attempts)


def post(payload: dict, key: str, attempts: int = ATTEMPTS) -> dict:
    """POST 模型接口：多 key 轮换 + 超时 + 指数退避/抖动。

    `attempts` 是这条请求最多试几次；每次换下一把 key（有配置多把时）。
    429/5xx/超时/连接断开都算可重试，参数错/无 key 不重试。
    """
    candidates = _key_candidates(key)
    if not candidates or not candidates[0]:
        preset = _preset()
        env_name = preset.env_key if preset else ENV_KEY
        raise VisionUnavailable(
            f"没有 API key。先设环境变量：$env:{env_name} = \"sk-...\""
            f"（key 不要写进任何文件）"
        )

    for attempt in range(attempts):
        attempt_key = candidates[attempt % len(candidates)]
        started = time.time()
        try:
            with open_url(_request_of(payload, attempt_key),
                          TIMEOUT_SEC) as response:
                body = json.loads(response.read().decode("utf-8"))
                _trace_call(payload, body, started, "")
                return body
        except urllib.error.HTTPError as exc:
            if exc.code in TRANSIENT_HTTP and attempt < attempts - 1:
                retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                time.sleep(_retry_delay(attempt, retry_after))
                continue
            _trace_call(payload, None, started, f"HTTP {exc.code}")
            raise VisionUnavailable(explain_http(exc)) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.HTTPException) as exc:
            # IncompleteRead 这类“连接被掐断/响应读一半”也算网络抖动，要重试；
            # 之前漏了它，一次半截响应就会把整条配镜任务炸掉。
            if attempt == attempts - 1:
                _trace_call(payload, None, started, f"网络错误：{exc}")
                raise VisionUnavailable(f"连不上模型服务：{exc}") from exc
            time.sleep(_retry_delay(attempt))
        except json.JSONDecodeError as exc:
            _trace_call(payload, None, started, f"非 JSON：{exc}")
            raise VisionUnavailable(f"接口返回的不是 JSON：{exc}") from exc
    raise VisionUnavailable("模型服务连续失败")


_TRACE_LOCK = threading.Lock()


def _trace_call(payload: dict, body: dict | None, started: float, error: str) -> None:
    """只给模型对比用：设了 MIMO_TRACE_PATH 就把每次调用的 token/耗时追加成 JSONL。

    正常跑片子不设这个环境变量，什么都不写。
    """
    path = os.environ.get("MIMO_TRACE_PATH")
    if not path:
        return
    usage = (body or {}).get("usage") or {}
    images = 0
    for message in payload.get("messages") or []:
        content = message.get("content")
        if isinstance(content, list):
            images += sum(1 for part in content if part.get("type") == "image_url")
    record = {
        "ts": round(time.time(), 3),
        "model": payload.get("model"),
        "ms": round((time.time() - started) * 1000),
        "images": images,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "error": error,
    }
    with _TRACE_LOCK:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _request_of(payload: dict, key: str) -> urllib.request.Request:
    return urllib.request.Request(
        current_base_url(), data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )


def explain_http(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        detail = exc.read().decode("utf-8", "replace")[:200]
    except Exception:  # noqa: BLE001 —— 读不到就算了，别把原始报错盖掉
        pass

    hints = {
        401: "key 不对或已失效",
        403: "这个 key 没权限用这个模型",
        429: "调用太频繁或额度用完了，歇一会儿再试",
        400: "请求有问题（图太大、模型名写错都可能）",
    }
    return f"模型服务返回 {exc.code}：{hints.get(exc.code, '')}。{detail}"
