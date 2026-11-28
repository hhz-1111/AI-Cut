"""本机设置接口：模型服务（qwen / mimo）+ 三把 key 的填写状态和保存。

- 模型服务：当前 provider + 每个 provider 的 key；只回尾号，**永远不回明文**
- 旧的 vision 分组映射到当前 active provider（旧前端/脚本继续可用）
- hifly / fish 保持原功能

环境变量优先级最高（见 `infra/llm_presets.py`）。保存后**立刻生效**：
重新解析 provider/key，并重建检测（见 `app.apply_llm_settings`）。
"""

import os
from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..infra import llm_presets
from ..infra.config_defaults import ENV_FISH_KEY, ENV_HIFLY_KEY, ENV_VISION_KEY
from ..infra.settings import KEY_FIELDS, TAIL, field_of

router = APIRouter()

ENV_NAMES = {
    "vision": ENV_VISION_KEY,
    "hifly": ENV_HIFLY_KEY,
    "fish": ENV_FISH_KEY,
}


class KeyBody(BaseModel):
    key: str = ""


class KeyStatus(BaseModel):
    configured: bool
    hint: str = ""
    #: 环境变量里也有 key 时，界面上要说清"当前用的是环境变量那份"
    from_env: bool = False


class LlmProviderStatus(BaseModel):
    """一个模型服务在界面上的状态（契约字段，顺序/名字不许改）。"""

    id: str
    label: str
    model: str
    base_url: str
    configured: bool
    hint: str = ""
    from_env: bool = False


class LlmSettings(BaseModel):
    active: str
    providers: list[LlmProviderStatus]


class ActiveBody(BaseModel):
    #: 非法值由 pydantic 直接给 422（契约要求）
    provider: Literal["qwen", "mimo"]


def _tail(key: str) -> str:
    return f"尾号 {key[-TAIL:]}" if key else ""


def _provider_status(request: Request, provider: str) -> LlmProviderStatus:
    """某个 provider 的状态：模型/base_url 用实际生效值（环境变量可覆盖），key 只回尾号。"""
    preset = llm_presets.preset_of(provider)
    stored = request.app.state.local_settings.llm_key(provider)
    env_keys = llm_presets.env_keys(preset)
    if not env_keys and llm_presets.env_key(preset):
        env_keys = [llm_presets.env_key(preset)]
    keys = env_keys or request.app.state.local_settings.llm_keys(provider)
    current = keys[0] if keys else stored
    hint = _tail(current)
    if len(keys) > 1:
        hint = f"{hint} · 共 {len(keys)} 把"
    return LlmProviderStatus(
        id=preset.id, label=preset.label,
        model=llm_presets.resolved_model(preset),
        base_url=llm_presets.resolved_base_url(preset),
        configured=bool(current), hint=hint, from_env=bool(env_keys))


def _llm_settings(request: Request) -> LlmSettings:
    return LlmSettings(
        active=request.app.state.local_settings.llm_provider(),
        providers=[_provider_status(request, provider)
                   for provider in llm_presets.PROVIDERS])


def _apply(request: Request) -> None:
    """保存后立刻生效：重建检测。延迟 import 躲开 app↔routes 的 import 环。"""
    from .app import apply_llm_settings
    apply_llm_settings(request.app)


def _forget_legacy(request: Request) -> None:
    """用户显式保存过新设置，就不再拿升级前那把老 key 兜底。"""
    request.app.state.llm_legacy_key = ""


@router.get("/settings/llm", response_model=LlmSettings, tags=["settings"])
def get_llm_settings(request: Request) -> LlmSettings:
    return _llm_settings(request)


@router.put("/settings/llm/active", response_model=LlmSettings, tags=["settings"])
def put_llm_active(request: Request, body: ActiveBody) -> LlmSettings:
    _forget_legacy(request)
    request.app.state.local_settings.set_llm_provider(body.provider)
    _apply(request)
    return _llm_settings(request)


@router.put("/settings/llm/{provider}/key", response_model=LlmProviderStatus,
            tags=["settings"])
def put_llm_key(request: Request, provider: str, body: KeyBody) -> LlmProviderStatus:
    if not llm_presets.is_provider(provider):
        raise HTTPException(status_code=404, detail=f"不认识的模型服务：{provider}")
    _forget_legacy(request)
    state = request.app.state
    state.local_settings.set_llm_key(provider, body.key)
    # 即使是"另一个 provider"也要重建：切过去时当前 provider 的 key 可能刚配好
    _apply(request)
    return _provider_status(request, provider)


def _vision_status(request: Request) -> KeyStatus:
    """旧 vision 分组 = 当前 active provider 的 key 状态。"""
    status = _provider_status(request, request.app.state.local_settings.llm_provider())
    return KeyStatus(configured=status.configured, hint=status.hint,
                     from_env=status.from_env)


def _status(request: Request, kind: str) -> KeyStatus:
    state = request.app.state
    if kind == "vision":
        return _vision_status(request)
    stored = state.local_settings.status(kind)
    env_key = str(os.environ.get(ENV_NAMES[kind], "")).strip()
    current = str(getattr(state.config, field_of(kind), "")).strip()
    return KeyStatus(configured=bool(current),
                     hint=stored["hint"],
                     from_env=bool(env_key))


def _save_key(request: Request, kind: str, key: str) -> None:
    """存 key + 换一份配置。vision 映射到当前 provider，并重建检测。"""
    state = request.app.state
    if kind == "vision":
        _forget_legacy(request)
        state.local_settings.set_llm_key(state.local_settings.llm_provider(), key)
        # 老前端/启动器还在读旧字段：同步一份，升级后继续能用
        state.local_settings.set_key("vision", key)
        _apply(request)
        return
    state.local_settings.set_key(kind, key)
    stored = state.local_settings.key(kind)
    env_key = str(os.environ.get(ENV_NAMES[kind], "")).strip()
    state.config = replace(
        state.config, **{field_of(kind): env_key or stored})


@router.get("/settings/keys", response_model=dict[str, KeyStatus], tags=["settings"])
def get_keys(request: Request) -> dict[str, KeyStatus]:
    return {kind: _status(request, kind) for kind in KEY_FIELDS}


@router.put("/settings/keys/{kind}", response_model=KeyStatus, tags=["settings"])
def put_key(request: Request, kind: str, body: KeyBody) -> KeyStatus:
    if kind not in KEY_FIELDS:
        raise HTTPException(status_code=404, detail=f"不认识的 key 分组：{kind}")
    _save_key(request, kind, body.key)
    return _status(request, kind)


# 旧接口保留：现有前端/脚本继续可用。
@router.get("/settings/vision", response_model=KeyStatus, tags=["settings"])
def get_vision_key(request: Request) -> KeyStatus:
    return _vision_status(request)


@router.put("/settings/vision", response_model=KeyStatus, tags=["settings"])
def put_vision_key(request: Request, body: KeyBody) -> KeyStatus:
    _save_key(request, "vision", body.key)
    return _vision_status(request)
