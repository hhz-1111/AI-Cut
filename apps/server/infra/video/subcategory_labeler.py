"""给每段文案判"更像原片大类的哪个子类"。一条片子一次文本调用。

为什么不用字面匹配：文案很少原样说子类名 ——「肚子上的肉」对不上「腰腹」、
「蝴蝶袖」对不上「手臂」、「驼背」对不上「肩背」，字面重合基本为零。
模型天然理解近似词/模糊词，一次批量调用就能判完整条片子（纯文字、便宜、可缓存）。

输出只做**排序提示**（权重 0.12），不做硬约束；判"不确定"就不加分。
没有模型 key 时返回空表，配镜退回字面重合兜底，不会因此失败。
"""


from ...domain.video.project import Project
from . import cache
from .vision import MODEL, ask_json

from ..project.cache_fs import cache_key
#: 提示词版本。改提示词/输出格式就 +1 —— 缓存靠它失效。
PROMPT_VERSION = "1"
CACHE_NAME = "subcategory_hints.json"
CACHE_VERSION = f"1-{PROMPT_VERSION}"
MAX_TOKENS = 1600
ATTEMPTS = 3

#: 模型答这几个词都算"拿不准"。
PROMPT = """下面是一条口播视频里若干段"要换空镜的片段"。每段给了：正在说的话、原片这一镜属于哪个大类、该大类下可选的子类。

请给每段选一个**最贴近这段话的子类**；拿不准就写「不确定」。

规则：
- 只能从该段给出的子类里选，**不要跨大类**；
- 文案常用近似词/模糊词（比如「肚子上的肉」= 腰腹、「蝴蝶袖」= 手臂、「驼背」= 肩背），按意思判断；
- 没有合适的就写「不确定」，别硬选。

只回一个 JSON，不要别的文字：
{{"hints": [{{"n": 1, "subcategory": "腰腹"}}]}}

段落：
{rows}
"""


def hints_of(asset_key: str, rows: list[dict], project: Project, cache_path,
             key: str = "") -> dict[int, str]:
    """返回 {起始帧: 子类完整路径}；没判出来的段不在表里。

    rows: [{"start_frame": int, "text": str, "category": str}]
    """
    prepared = [_row(item, project) for item in rows]
    usable = [item for item in prepared if item["children"]]
    if not usable or project is None:
        return {}

    signature = _signature(usable)
    cached = cache.load(cache_path, CACHE_VERSION, lambda item: item).get(asset_key)
    if isinstance(cached, dict) and cached.get("signature") == signature:
        return _decode(cached.get("leaves") or [], usable)

    answers = _ask(usable, key)
    leaves = [answers.get(item["start_frame"], "") for item in usable]
    _remember(cache_path, asset_key, {"signature": signature, "leaves": leaves})
    return _decode(leaves, usable)


def _row(item: dict, project: Project) -> dict:
    category = str(item.get("category") or "")
    scope = project.category_scope(category) if category else ()
    children = [name for name in scope if name != category]
    return {"start_frame": int(item.get("start_frame", 0)),
            "text": str(item.get("text") or ""),
            "category": category,
            "children": children}


def _decode(leaves, usable: list[dict]) -> dict[int, str]:
    """缓存里存的是子类叶子名；这里补回完整路径，并且只认当前清单里的。"""
    result: dict[int, str] = {}
    for item, leaf in zip(usable, leaves):
        text = str(leaf or "").strip()
        if not text:
            continue
        name = text.rsplit("/", 1)[-1]
        if name not in [child.rsplit("/", 1)[-1] for child in item["children"]]:
            continue
        result[item["start_frame"]] = f"{item['category']}/{name}"
    return result


def _ask(usable: list[dict], key: str) -> dict[int, str]:
    data = ask_json([], PROMPT.format(rows=_unit_list(usable)),
                    check=_looks_like_hints, key=key, model=MODEL,
                    max_tokens=MAX_TOKENS, attempts=ATTEMPTS,
                    thinking="disabled")
    found: dict[int, str] = {}
    for item in (data or {}).get("hints") or []:
        try:
            position = int(item.get("n", 0))
        except (TypeError, ValueError):
            continue
        if 1 <= position <= len(usable):
            found[usable[position - 1]["start_frame"]] = str(item.get("subcategory") or "")
    return found


def _unit_list(usable: list[dict]) -> str:
    return "\n".join(
        f"{index + 1}. 话：{item['text'] or '（没读到文案）'} ｜ 原片大类：{item['category']}"
        f" ｜ 可选子类：{'、'.join(_leaf(name) for name in item['children'])}"
        for index, item in enumerate(usable))


def _leaf(path: str) -> str:
    return str(path).rsplit("/", 1)[-1]


def _signature(usable: list[dict]) -> str:
    """子类清单变了（加/删/改名）缓存就失效。"""
    rows = [(item["category"], tuple(item["children"])) for item in usable]
    raw = "|".join(f"{category}:{'/'.join(children)}" for category, children in rows)
    return cache_key(raw, digest_len=None, algo="sha256")


def _remember(cache_path, asset_key: str, value: dict) -> None:
    existing = cache.load(cache_path, CACHE_VERSION, lambda item: item)
    existing[asset_key] = value
    cache.save(cache_path, CACHE_VERSION, existing)


def cache_path_of(workspace):
    from pathlib import Path
    return Path(workspace) / CACHE_NAME


def _looks_like_hints(data: dict) -> bool:
    hints = data.get("hints")
    return isinstance(hints, list) and bool(hints) and all(
        isinstance(item, dict) and isinstance(item.get("n"), int) for item in hints)


