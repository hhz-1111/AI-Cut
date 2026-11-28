"""本机设置：AI key 这类"每台机器不一样、又不该进版本库"的东西。

为什么放 workspace/settings.json：
  · `config/` 下的文件容易被误提交，而 key 是密钥（config.py 里早就写了这条顾虑）
  · `workspace/` 本来就是本机数据（缓存/回收站都在这），不进版本库

**接口只回"填没填 + 尾号"，永远不回明文** —— 界面只要知道状态，不需要看到全文。
环境变量优先级更高（开发/部署用它覆盖），见 config.py。
"""

import threading
from pathlib import Path

from . import llm_presets
from .project.json_io import read_json_or, write_json_atomic

#: 只留尾号给人确认"填对了没有"，别把全文漏到界面上
TAIL = 4

#: 界面上的 key 分组 → 本机设置里的字段名
KEY_FIELDS = {
    "vision": "vision_api_key",
    "hifly": "hifly_api_key",
    "fish": "fish_api_key",
}

#: 当前模型服务（qwen/mimo）存在这个字段里；老版本没有它
LLM_PROVIDER_FIELD = "llm_provider"


def field_of(kind: str) -> str:
    """把界面上的 key 分组换成存储字段；写错要当场报，别悄悄存到别处。"""
    try:
        return KEY_FIELDS[str(kind)]
    except KeyError as exc:
        raise ValueError(f"不认识的 key 分组：{kind!r}") from exc


class LocalSettings:
    def __init__(self, path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> dict:
        with self._lock:
            return _read(self._path)

    def key(self, kind: str) -> str:
        return str(self.load().get(field_of(kind), "")).strip()

    def set_key(self, kind: str, key: str) -> None:
        """空字符串 = 清掉。"""
        field = field_of(kind)
        with self._lock:
            items = _read(self._path)
            value = str(key or "").strip()
            if value:
                items[field] = value
            else:
                items.pop(field, None)
            _write(self._path, items)

    def status(self, kind: str) -> dict:
        """给界面看的：填没填、尾号是多少（**不回明文**）。"""
        key = self.key(kind)
        return {"configured": bool(key),
                "hint": f"尾号 {key[-TAIL:]}" if key else ""}

    # ---------- 模型服务（qwen / mimo） ----------

    def llm_provider(self) -> str:
        """当前模型服务。老设置文件（只有一把 vision key）按 MiMo 继续跑。

        为什么老机器默认 MiMo：那把 vision_api_key 历史上就是 MiMo 的 key，
        升级后直接切成 qwen 会拿一把 MiMo 的 key 去打 qwen 的网关。
        """
        data = self.load()
        value = str(data.get(LLM_PROVIDER_FIELD) or "").strip()
        if llm_presets.is_provider(value):
            return value
        return "mimo" if str(data.get("vision_api_key") or "").strip() \
            else llm_presets.DEFAULT_PROVIDER

    def set_llm_provider(self, provider: str) -> None:
        preset = llm_presets.preset_of(provider)
        with self._lock:
            items = _read(self._path)
            items[LLM_PROVIDER_FIELD] = preset.id
            _write(self._path, items)

    def llm_key(self, provider: str) -> str:
        """某个 provider 在本机设置里填的 key。"""
        preset = llm_presets.preset_of(provider)
        field = f"llm_key_{preset.id}"
        data = self.load()
        value = str(data.get(field) or "").strip()
        if value or preset.id != "mimo" or LLM_PROVIDER_FIELD in data:
            return value
        # 升级迁移：老设置只有 vision_api_key，那一直是 MiMo 的 key
        return str(data.get("vision_api_key") or "").strip()

    def llm_keys(self, provider: str) -> list[str]:
        """某个 provider 配的多把 key（同一网关/模型）；没配列表就退回单 key。"""
        preset = llm_presets.preset_of(provider)
        data = self.load()
        rows = data.get(llm_presets.key_list_field(preset))
        keys = [str(item).strip() for item in rows or [] if str(item).strip()] \
            if isinstance(rows, list) else []
        primary = self.llm_key(provider)
        if primary and primary not in keys:
            keys.insert(0, primary)
        return keys

    def set_llm_key(self, provider: str, key: str) -> None:
        """空字符串 = 清掉。允许一次填多把（逗号/换行分隔），第一把为主 key。"""
        preset = llm_presets.preset_of(provider)
        field = f"llm_key_{preset.id}"
        keys = llm_presets.split_keys(key)
        with self._lock:
            items = _read(self._path)
            if keys:
                old_primary = str(items.get(field) or "").strip()
                items[field] = keys[0]
                if len(keys) > 1:
                    items[llm_presets.key_list_field(preset)] = keys
                else:
                    # 界面只改主 key 时，不要把已配置的备用 key 一起清掉；
                    # 要清空整组请传空字符串，要改全量请用 set_llm_keys。
                    existing = items.get(llm_presets.key_list_field(preset))
                    if isinstance(existing, list) and existing:
                        rest = [item for item in existing
                                if item not in (old_primary, keys[0])]
                        items[llm_presets.key_list_field(preset)] = [keys[0]] + rest
                    else:
                        items.pop(llm_presets.key_list_field(preset), None)
            else:
                items.pop(field, None)
                items.pop(llm_presets.key_list_field(preset), None)
            _write(self._path, items)

    def set_llm_keys(self, provider: str, keys: list[str]) -> None:
        """直接存多把 key（CLI/部署脚本用）；第一把同时写进主 key 字段。"""
        preset = llm_presets.preset_of(provider)
        cleaned = []
        for item in keys:
            for part in llm_presets.split_keys(item):
                if part not in cleaned:
                    cleaned.append(part)
        with self._lock:
            items = _read(self._path)
            if cleaned:
                items[f"llm_key_{preset.id}"] = cleaned[0]
                items[llm_presets.key_list_field(preset)] = cleaned
            else:
                items.pop(f"llm_key_{preset.id}", None)
                items.pop(llm_presets.key_list_field(preset), None)
            _write(self._path, items)

    # 旧接口保留：现有调用方和测试不用改。
    def vision_key(self) -> str:
        return self.key("vision")

    def set_vision_key(self, key: str) -> None:
        self.set_key("vision", key)

    def vision_status(self) -> dict:
        return self.status("vision")


def _read(path: Path) -> dict:
    data = read_json_or(path, {})
    return data if isinstance(data, dict) else {}


def _write(path: Path, items: dict) -> None:
    write_json_atomic(path, items)


def stored_key(workspace, field: str = "vision_api_key") -> str:
    """本机设置里填的 key（界面配置的）。环境变量优先，见 config._api_key。"""
    return str(LocalSettings(Path(workspace) / "settings.json").load().get(field, "")).strip()
