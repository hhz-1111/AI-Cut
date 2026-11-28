"""读效果包里的 `%SerializedFormat%@` 二进制（材质 / RT / xshader）。

为什么单独一个文件：解析二进制这块逻辑只干一件事——把剪映的序列化容器翻成 dict，
和「业务上要哪些字段」解耦。名称表用 cccreator.dll，和做花字时那套（scripts/huazi）一致。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "huazi"))
import amg_serialized as amg  # noqa: E402

# 名称哈希表从这个 dll 里挖（剪映 11.6 固定路径，缺了会明确报错，不静默降级）
DEFAULT_DLL = Path(r"D:\JianyingPro\11.6.0.14552\cccreator.dll")
_NAMES: dict[int, str] = {}


def names(dll: Path = DEFAULT_DLL) -> dict[int, str]:
    if not _NAMES:
        if not dll.is_file():
            raise FileNotFoundError(f"名称表来源不存在：{dll}（剪映装到别的版本就把路径传进来）")
        _NAMES.update(amg.build_dictionary(dll))
    return _NAMES


def _plain(value):
    """把 [(字段名哈希, 值)] 翻成 {字段名: 值}；哈希翻不出来的保留 hex。

    只有「第一个元素是 int（字段名哈希）」的二元组才算字段表。不能只看长度=2：
    LocalRef 也是二元组 `("local", 3)`，当成字段表会被 dict 化，
    一下把 `shaders.gles2` 这种引用列表压成只剩最后一个（渲染器就拿不到 shader 名了）。
    另外 tag=35 的字段（Map）解析器直接给 dict，也要递归，否则里面的 external 引用
    会保持 tuple（JSON 写出来是 list，和这里的类型对不上）。
    """
    if isinstance(value, dict):
        return {str(key): _plain(child) for key, child in value.items()}
    if isinstance(value, list):
        if value and all(_is_field_pair(item) for item in value):
            return {_key(name): _plain(child) for name, child in value}
        return [_plain(item) for item in value]
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


def _is_field_pair(item) -> bool:
    """字段表的一行 = (字段名, 值)。字段名是哈希（int）或已翻好的名字（str）；
    但 LocalRef/ExternalRef 也是二元组（("local", 4)、("external", …)），要排除掉。"""
    if not (isinstance(item, tuple) and len(item) == 2):
        return False
    first = item[0]
    return isinstance(first, int) or (isinstance(first, str) and first not in ("local", "external"))


def _key(name) -> str:
    return names().get(name, hex(name)) if isinstance(name, int) else str(name)


def records(path: Path) -> list[dict]:
    """一个序列化文件 → [{id, type, version, fields:dict}]。"""
    rows = []
    for record in amg.container(path.read_bytes()):
        type_name, version, fields = amg.parse_record(record, names())
        rows.append({"id": record["id"], "type": type_name, "version": version,
                     "fields": _plain(fields)})
    return rows


def external_uri(value):
    """`["external", 版本, 类型哈希, tag, uri, target]` → uri；本来不是引用就原样返回。"""
    if isinstance(value, (list, tuple)) and len(value) >= 5:
        return value[4]
    return value


def material(path: Path) -> dict:
    f = records(path)[0]["fields"]
    props = f["properties"]
    return {
        "name": f.get("name", ""),
        "xshader": external_uri(f.get("xshader")),
        "renderQueue": f.get("renderQueue"),
        "floatmap": props["floatmap"],
        "vec3map": props["vec3map"],
        "vec2map": props["vec2map"],
        "intmap": props["intmap"],
        "texmap": {k: external_uri(v) for k, v in props["texmap"].items()},
        "enabledMacros": f.get("enabledMacros", {}),
    }


def render_texture(path: Path) -> dict:
    f = records(path)[0]["fields"]
    return {"width": f.get("width"), "height": f.get("height"),
            "percent": [f.get("pecentX"), f.get("pecentY")],
            "format": f.get("colorFormat"), "shared": f.get("shared"),
            "type": records(path)[0]["type"]}


def xshader_passes(path: Path) -> list[dict]:
    """xshader → 逐 pass 的 {name, rt, blend, shaders}；着色器源码路径从同文件的 Shader 记录取。"""
    rows = records(path)
    sources = {r["id"]: r["fields"].get("sourcePath") for r in rows if r["type"] == "Shader"}
    out = []
    for index, p in enumerate(rows[0]["fields"]["passes"]):
        refs = (p.get("shaders") or {}).get("gles2", [])
        rt = external_uri(p.get("renderTexture"))
        out.append({"index": index, "name": p["name"], "rt": rt or "output",
                    "blend": blend_of(p), "shaders": [sources.get(ref[1]) for ref in refs]})
    return out


def blend_of(pass_: dict) -> dict:
    """有些 pass（比如只做渲染状态切换的 blend pass）没有 colorBlend，别直接下标崩掉。"""
    color = (pass_.get("renderState") or {}).get("colorBlend") or {}
    attachments = color.get("attachments") or []
    if not attachments:
        return {"enable": False, "src": None, "dst": None}
    attach = attachments[0]
    return {"enable": attach.get("blendEnable"), "src": attach.get("srcColorBlendFactor"),
            "dst": attach.get("dstColorBlendFactor")}
