"""Lua 表字面量解析（只吃数字/字符串/布尔/嵌套表，够读剪映效果包的 AEData）。

为什么要单独一个文件：效果包里 AEData.lua 是唯一需要我们解析的 Lua 数据文件，
把它和「读包/读 shader」分开，换包时只动这一处。
不引第三方 Lua 解释器：语法太窄，一个 tokenizer + 递归下降就够了。
"""

from __future__ import annotations

import re

_TOKEN = re.compile(r"""
    \s+|--[^\n]*|
    (?P<str>"(?:[^"\\]|\\.)*")|
    (?P<num>-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|
    (?P<punct>[{}\[\]=,])|
    (?P<name>[A-Za-z_]\w*)
""", re.VERBOSE)


def parse_lua_table(text: str, anchor: str):
    """取 `anchor = { ... }` 右边的表并解析。anchor 例如 'data.ae_attribute'。"""
    tokens = _tokens(_balanced_table(text, _table_start(text, anchor)))
    return _parse_value(tokens, 0)[0]


def _tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match:
            raise ValueError(f"Lua 表解析卡在 {text[pos:pos + 40]!r}")
        pos = match.end()
        if match.lastgroup:
            out.append((match.lastgroup, match.group(match.lastgroup)))
    return out


def _scalar(kind: str, text: str):
    if kind == "str":
        return text[1:-1]
    if kind == "num":
        # 保留 Lua 原文的 int/float 之分：`0` → 0，`0.` → 0.0（语义一样，JSON 多 2 个字符）。
        # 别把它统一成 int，否则配置和原文对不上、别人重跑会看到「莫名其妙」的差异。
        return float(text) if any(c in text for c in ".eE") else int(text)
    return {"true": True, "false": False}.get(text)


def _parse_value(tokens, i):
    kind, text = tokens[i]
    if text == "{":
        return _parse_table(tokens, i + 1, _table_is_dict(tokens, i + 1))
    return _scalar(kind, text), i + 1


def _parse_table(tokens, i, dict_mode):
    """i 指向 '{' 之后；返回 (值, 下一个位置)。带 key 的表给 dict，否则 list。"""
    items = {} if dict_mode else []
    while i < len(tokens) and tokens[i][1] != "}":
        if tokens[i][1] == "[":
            key_kind, key_text = tokens[i + 1]
            value, i = _parse_value(tokens, i + 4)  # 跳过 [ key ] =
            items[_scalar(key_kind, key_text)] = value
        else:
            value, i = _parse_value(tokens, i)
            items.append(value)
        if i < len(tokens) and tokens[i][1] == ",":
            i += 1
    return items, i + 1


def _table_is_dict(tokens, i) -> bool:
    return i + 1 < len(tokens) and tokens[i][1] == "[" and tokens[i + 2][1] == "]"


def _table_start(text: str, anchor: str) -> int:
    """anchor 后面紧跟的那张表的 '{' 位置。

    有的包是 `local ae_attribute = {...}` 后面再 `data.ae_attribute = ae_attribute`
    （冰雪包就这样），所以整串找不到表时退回用最后一段名字再找一次。
    """
    for name in (anchor, anchor.rsplit(".", 1)[-1]):
        pos = text.find(name)
        if pos < 0:
            continue
        brace = text.find("{", pos)
        gap = text[pos + len(name):brace] if brace > 0 else "x"
        if gap.strip() in ("", "="):
            return brace
    raise ValueError(f"Lua 里找不到 {anchor} 对应的表")


def _balanced_table(text: str, start: int) -> str:
    """从 start 处的 '{' 截到配对的 '}'。

    不能直接 `text[start:]`：文件后面还有 Lua 代码（`data.ae_attribute = ae_attribute`
    这种带点号的赋值），tokenizer 会不认识点号而报错。
    """
    depth, i, in_str = 0, start, False
    while i < len(text):
        ch, i = text[i], i + 1
        if in_str:
            i += 1 if ch == "\\" else 0
            in_str = ch != '"'
            continue
        if ch == '"':
            in_str = True
            continue
        if text[i - 1:i + 1] == "--":
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline + 1
            continue
        depth += _brace_delta(ch)
        if depth == 0 and ch == "}":
            return text[start:i]
    raise ValueError("Lua 表没闭合")


def _brace_delta(ch: str) -> int:
    if ch == "{":
        return 1
    return -1 if ch == "}" else 0
