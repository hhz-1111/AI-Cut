"""调用小米 MiMo 的多模态接口。

哪来的：https://mimo.mi.com/docs/zh-CN/quick-start/summary/model
  · BASE_URL  https://api.xiaomimimo.com/v1 （OpenAI 兼容）
  · 模型      mimo-v2.6-flash（快、便宜，适合"量大、判断简单"的活）
              要更准可以换 mimo-v2.6-pro

**key 只从环境变量读，绝不写进文件、绝不打进日志。**
跑之前先设：$env:MIMO_API_KEY = "sk-..."

放 scripts 不放 apps：这是实验工具（造标准答案用的）。
等检测器定型，再决定生产环境要不要调 API —— 那时的代码该写在 infra 里，
而且要能整个关掉（本地跑不联网）。
"""

import base64
import json
import os
import urllib.error
import urllib.request

BASE_URL = "https://api.xiaomimimo.com/v1/chat/completions"
ENV_KEY = "MIMO_API_KEY"

DEFAULT_MODEL = "mimo-v2.6-flash"
TIMEOUT_SEC = 120


class MimoError(RuntimeError):
    """调不通。消息要说人话 —— 常见的是 key 没设、额度没了、图太大。"""


def api_key() -> str:
    key = os.environ.get(ENV_KEY, "").strip()
    if not key:
        raise MimoError(
            f"没有 API key。先设环境变量：$env:{ENV_KEY} = \"sk-...\"\n"
            f"（key 不要写进任何文件）"
        )
    return key


def describe_image(images, prompt: str, model: str = DEFAULT_MODEL) -> str:
    """让模型看一到几张图，按 prompt 回答。

    图走 base64 内联 —— 本机的帧没地方传，而且用户素材不该上传到别处再拉回来。

    传多张是因为一个镜头里可能夹着切镜，只看中间那张会判错。
    """
    if isinstance(images, (bytes, bytearray)):
        images = [images]

    content: list[dict] = [
        {"type": "image_url", "image_url": {"url": _data_url(image)}} for image in images
    ]
    content.append({"type": "text", "text": prompt})

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_completion_tokens": 300,
        # 判断类任务要稳，不要发散
        "temperature": 0.1,
    }
    body = _post(payload)
    return body["choices"][0]["message"]["content"]


def _data_url(image_bytes: bytes) -> str:
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _post(payload: dict) -> dict:
    request = urllib.request.Request(
        BASE_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key()}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SEC) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise MimoError(_explain_http(exc)) from exc
    except urllib.error.URLError as exc:
        raise MimoError(f"连不上 MiMo：{exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise MimoError(f"接口返回的不是 JSON：{exc}") from exc


def _explain_http(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        detail = exc.read().decode("utf-8", "replace")[:300]
    except Exception:  # noqa: BLE001 —— 读不到就算了，别把原始报错盖掉
        pass

    hints = {
        401: "key 不对或已失效",
        403: "这个 key 没权限用这个模型",
        429: "调用太频繁或额度用完了，歇一会儿再试",
        400: "请求有问题（图太大、模型名写错都可能）",
    }
    return f"MiMo 返回 {exc.code}：{hints.get(exc.code, '')}。{detail}"
