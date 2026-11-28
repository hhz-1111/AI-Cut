"""模型服务预设：qwen3.8-flash（默认，走中转网关）/ 小米 MiMo。

字段名、URL、请求体约定见 `.scratch/coordination/llm-settings-contract.md`，
**这份文件就是后端侧的契约**：界面只认这里的 provider id / 显示名 / 模型名。

为什么模型名和地址不做成界面可填：用户只需要"选服务商、填 key"；模型换来换去
既容易填错，也让缓存失效逻辑没法解释。开发/自动化用环境变量覆盖即可（优先级最高）。

qwen 额外请求体 `enable_thinking=false`：中转网关上的 qwen 默认会先"思考"很久，
排空镜/读字幕这种只回 JSON 的调用又慢又贵；关掉后输出口径不变。
"""

import os
from dataclasses import dataclass, field

#: 没配置时默认用通义千问（用户 2026-11-22 拍板）
DEFAULT_PROVIDER = "qwen"
#: 界面上的 provider 顺序固定：默认的排第一
PROVIDERS = ("qwen", "mimo")

#: 本机设置里存 key 的字段名（workspace/settings.json）
KEY_FIELDS = ("llm_key_qwen", "llm_key_mimo")
#: 一个 provider 可以配多把 key（同一网关/同一模型）。逗号/换行分隔，按顺序轮换；
#: 网关是按 key 还是按账号限流，只能靠实测，所以这里只提供轮换，不假设额度翻倍。
KEY_LIST_FIELDS = {"qwen": "llm_keys_qwen", "mimo": "llm_keys_mimo"}
KEY_LIST_ENV = {"qwen": "LLM_API_KEYS", "mimo": "MIMO_API_KEYS"}


@dataclass(frozen=True)
class Preset:
    """一个模型服务的固定参数。环境变量名也放这里，读的地方只有一处。"""

    id: str
    label: str
    model: str
    base_url: str
    env_key: str
    env_base_url: str
    env_model: str
    #: 判类/OCR/素材画像的抽帧宽度（0 = 原尺寸）。压帧参数跟着 provider 走：
    #: 用户只选服务商，不用再手工配环境变量（实测 qwen 按原尺寸一条片要 ¥2+）。
    classify_width: int
    ocr_width: int
    #: 素材画像抽帧宽度。qwen 也走压帧口径；mimo 保留原口径（480）
    profile_width: int
    #: 发请求时要额外带上的请求体字段（qwen 关思考；mimo 不加）
    extra_body: dict = field(default_factory=dict)


PRESETS = {
    "qwen": Preset(
        id="qwen", label="通义千问", model="qwen3.8-flash",
        base_url="https://llm.gw.dachensky.com/v1/chat/completions",
        env_key="LLM_API_KEY", env_base_url="LLM_BASE_URL", env_model="LLM_MODEL",
        classify_width=360, ocr_width=320, profile_width=360,
        extra_body={"enable_thinking": False},
    ),
    "mimo": Preset(
        id="mimo", label="小米 MiMo", model="mimo-v2.6-pro",
        base_url="https://api.xiaomimimo.com/v1/chat/completions",
        env_key="MIMO_API_KEY", env_base_url="MIMO_BASE_URL", env_model="MIMO_MODEL",
        classify_width=0, ocr_width=480, profile_width=480,
    ),
}


def preset_of(provider: str) -> Preset:
    """按 id 取预设；写错了当场报错，别悄悄回退到默认（那会让人以为切成功了）。"""
    try:
        return PRESETS[str(provider)]
    except KeyError as exc:
        raise ValueError(f"不认识的模型服务：{provider!r}") from exc


def is_provider(provider: str) -> bool:
    return str(provider) in PRESETS


def env_key(preset: Preset) -> str:
    """这个 provider 从环境变量拿到的 key（没设就是空串）。"""
    return os.environ.get(preset.env_key, "").strip()


def resolved_key(preset: Preset, stored: str = "") -> str:
    """实际要用的 key：环境变量优先，其次本机设置。"""
    keys = env_keys(preset)
    return keys[0] if keys else (env_key(preset) or str(stored or "").strip())


def split_keys(raw: str) -> list[str]:
    """把逗号/换行/空白分隔的多把 key 拆开并去重；单把 key 原样返回。"""
    parts = [part.strip() for part in str(raw or "").replace("\n", ",").split(",")]
    seen: list[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return seen


def env_keys(preset: Preset) -> list[str]:
    """环境变量里的多把 key（LLM_API_KEYS / MIMO_API_KEYS）；优先级最高。"""
    name = KEY_LIST_ENV.get(preset.id, "")
    if not name:
        return []
    return split_keys(os.environ.get(name, ""))


def key_list_field(preset: Preset) -> str:
    return KEY_LIST_FIELDS.get(preset.id, f"llm_keys_{preset.id}")


def resolved_model(preset: Preset) -> str:
    return os.environ.get(preset.env_model, "").strip() or preset.model


def resolved_base_url(preset: Preset) -> str:
    return os.environ.get(preset.env_base_url, "").strip() or preset.base_url


def extra_body(preset: Preset | None) -> dict:
    """发请求要额外加的字段（拷贝一份，调用方改了不污染预设）。"""
    return dict(preset.extra_body) if preset is not None else {}


def effective_width(preset: Preset | None, field_name: str, env_name: str,
                    fallback: int) -> int:
    """抽帧宽度：环境变量优先（开发覆盖），否则用 provider 预设，未装配用老默认。"""
    override = os.environ.get(env_name, "").strip()
    if override:
        return int(override)
    return int(getattr(preset, field_name)) if preset is not None else fallback
