"""让模型把"一次上屏的字幕行"分成句子：只回下标，绝不碰文字。

为什么值得多花一次纯文本调用：文案没有标点，光靠帧号看不出句子边界；
而素材片的切点必须落在句子边界上，否则一句话被两条素材各播一半。
一次调用约几百 token，可缓存，失败就回退（不阻塞配镜）。

**安全设计**：模型只输出「哪几条属于同一句」的编号（`[[1],[2,3],...]`），
我们不把文字发给它重写、也不采用它写的字 —— 所以这条链路在结构上不可能改字。
编号必须 1..N 每条恰好出现一次，不合法就整份丢弃。

缓存：`workspace/video_sentences.json`，key = 模型 + 提示词版本 + 全片文本 sha1；
文案变了、换模型、改提示词都会自然失效。
"""

import hashlib
from pathlib import Path

from ...domain.video.sentences import valid_groups
from . import cache
from .vision import MODEL, VisionUnavailable, api_key, ask_json, current_model

#: 提示词版本。改提示词/输出格式就 +1 —— 缓存靠它失效。
PROMPT_VERSION = "1"
CACHE_NAME = "video_sentences.json"
CACHE_VERSION = f"1-{PROMPT_VERSION}"
MAX_TOKENS = 2000

PROMPT = """下面是一条口播视频里按时间先后排好的 {count} 行画面字幕。
它们都没有标点，一条只代表**一次上屏**，不一定是完整的一句话。

请判断哪些连续的行属于**同一句话**（语义上是一句完整的话），按原顺序分组。

规则：
- 只能把**相邻**的行分到一组，不许跳行、不许改顺序；
- 1 到 {count} 每一行必须出现且只出现一次；
- 拿不准就单独成组（宁可切碎，不要把两句并成一句）；
- 只回编号，不要输出文字。

只回一个 JSON，不要别的文字：
{{"groups": [[1], [2, 3], [4]]}}

字幕行：
{rows}
"""


def grouper_for(asset_key: str, workspace, key: str = ""):
    """给 `domain.video.sentences.group_sentences` 用的分组器（闭包带缓存）。"""

    path = cache_path_of(workspace)

    def group(texts: list[str]) -> list[list[int]]:
        return groups_of(asset_key, list(texts), path, key=key)

    return group


def groups_of(asset_key: str, texts: list[str], cache_path,
              key: str = "") -> list[list[int]]:
    """一段片子的字幕行 → 句子分组（1 起、按序）。失败/没 key 返回空列表。"""
    if not texts:
        return []
    entry_key = _entry_key(texts)
    cached = _load(cache_path).get(entry_key)
    if isinstance(cached, dict):
        groups = valid_groups(cached.get("groups"), len(texts))
        if groups is not None:
            return _one_based(groups)

    if not api_key(key):
        return []   # 没配 key：直接回退，不报错（分组只是优化）
    try:
        answer = _ask(texts, key)
    except VisionUnavailable:
        return []   # 模型调不通：同样只回退
    groups = valid_groups(answer, len(texts)) if answer is not None else None
    if groups is None:
        return []
    _remember(cache_path, entry_key, _one_based(groups))
    return _one_based(groups)


def cache_path_of(workspace) -> Path:
    return Path(workspace) / CACHE_NAME


def _ask(texts: list[str], key: str) -> list | None:
    """只回编号的纯文本任务，关掉深度思考：MiMo pro 默认开着，思考时间比干活长。"""
    data = ask_json([], PROMPT.format(count=len(texts), rows=_rows_of(texts)),
                    check=_looks_like_answer, key=key, model=MODEL,
                    max_tokens=MAX_TOKENS, thinking="disabled")
    groups = data.get("groups") if isinstance(data, dict) else None
    return groups if isinstance(groups, list) else None


def _rows_of(texts: list[str]) -> str:
    return "\n".join(f"{index + 1}. {text}" for index, text in enumerate(texts))


def _looks_like_answer(data) -> bool:
    groups = data.get("groups") if isinstance(data, dict) else None
    return isinstance(groups, list) and bool(groups) and all(
        isinstance(group, list) and group for group in groups)


def _entry_key(texts: list[str]) -> str:
    """当前模型 + 提示词版本 + 全片文本 sha1（换 provider 旧分组作废）。"""
    digest = hashlib.sha1("\n".join(texts).encode("utf-8")).hexdigest()
    return f"{current_model()}|v{PROMPT_VERSION}|{digest}"


def _one_based(groups: list[list[int]]) -> list[list[int]]:
    return [[index + 1 for index in group] for group in groups]


def _load(cache_path) -> dict:
    return cache.load(cache_path, CACHE_VERSION, lambda item: item)


def _remember(cache_path, entry_key: str, groups: list[list[int]]) -> None:
    existing = _load(cache_path)
    existing[entry_key] = {"groups": groups}
    cache.save(cache_path, CACHE_VERSION, existing)
