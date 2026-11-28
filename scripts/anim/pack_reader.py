"""从剪映效果包目录里读参数（Lua / 序列化二进制 / shader 明文 / PNG 头）。

为什么要有这个文件：产品配置不能手抄。这个模块只负责「读文件并给出原始事实」，
不做任何取舍判断；取舍（哪个算 outer、哪个字段进配置）交给 build_effect_config.py。
Lua 表字面量的解析在 lua_table.py（冰雪包的 AEData.lua 写法不一样，那边要单独处理）。
"""

from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path

import serialized_reader as sr
from lua_table import parse_lua_table  # noqa: F401 —— 对外仍以 pr.parse_lua_table 暴露

# 剪映在本机的缓存根；换机器/换用户就用 --cache-root 覆盖，别改代码
CACHE_ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) \
    / "JianyingPro" / "User Data" / "Cache" / "effect"


def find_pack(effect_id: str, cache_root: Path | None = None) -> Path:
    """效果包目录：.../<id>/<hash>/。多个哈希目录按修改时间取最新。"""
    root = Path(cache_root) if cache_root else CACHE_ROOT
    candidates = [p for p in (root / effect_id).glob("*") if p.is_dir()]
    if not candidates:
        raise FileNotFoundError(f"找不到效果包 {effect_id}，在 {root / effect_id} 下没有子目录")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def read_text(pack: Path, rel: str) -> str:
    return (pack / rel).read_text(encoding="utf-8", errors="replace")


def read_json(pack: Path, rel: str):
    return json.loads(read_text(pack, rel))


def read_aedata(pack: Path) -> dict:
    """lua/modules/AEData.lua → {曲线名: [段, ...]}，数字和键名都原样。"""
    return parse_lua_table(read_text(pack, "lua/modules/AEData.lua"), "data.ae_attribute")


# ---------------------------------------------------------------- 常量/shader
def _last(pattern: str, text: str):
    found = re.findall(pattern, text)
    if not found:
        raise ValueError(f"匹配不到 {pattern}")
    return found[-1]


def _first(pattern: str, text: str):
    match = re.search(pattern, text)
    if not match:
        raise ValueError(f"匹配不到 {pattern}")
    return match.groups()


def read_script(pack: Path) -> dict:
    """lua/AnimScript.lua 的常量、序列路径、曲线用途、缩放系数。"""
    lua = read_text(pack, "lua/AnimScript.lua")
    kira = _first(r'(seq/WorldsMask/[\w%._]+)".*?min = (\d+), max = (\d+)', lua)
    lz = _first(r'(seq/LZ/[\w%._]+)".*?min = (\d+), max = (\d+)', lua)
    return {
        "maxFrame": int(_last(r"self\.maxFrame\s*=\s*(\d+)", lua)),
        "maxFrame2": int(_last(r"self\.maxFrame2\s*=\s*(\d+)", lua)),
        "radius": float(_last(r"self\.radius\s*=\s*([\d.]+)", lua)),
        "glow": float(_last(r"self\.glow\s*=\s*([\d.]+)", lua)),
        "RadiusOverSigma": float(_last(r"self\.RadiusOverSigma\s*=\s*([\d.]+)", lua)),
        "NormalizationSize": float(_last(r"self\.NormalizationSize\s*=\s*([\d.]+)", lua)),
        "line_delay": float(_last(r"self\.line_delay\s*=\s*([\d.]+)", lua)),
        "randomseed": int(_last(r"math\.randomseed\((\d+)\)", lua)),
        "kira": {"path": kira[0], "min": int(kira[1]), "max": int(kira[2])},
        "lz": {"path": lz[0], "min": int(lz[1]), "max": int(lz[2])},
        "progress_gain": float(_last(r'"u_progress"\.\.i,\s*_progress \* ([\d.]+)', lua)),
        "tim_gain": float(_last(r'"tim"\.\.i\s*,\s*_progress \* ([\d.]+)', lua)),
        "curves": _glow_curve_use(lua),
        "tints": _tints(lua),
        "scales": _scales(lua),
    }


def _glow_curve_use(lua: str) -> dict:
    """脚本里 4 个变量分别取哪条曲线（glowR/glowint 给 deepGlowMat，glowR1/glowint1 给 glowmat）。"""
    return dict(re.findall(r"(glowR1?|glowint1?)\s*=\s*self\.getVal\(\"(\w+)\"\)", lua))


def _tints(lua: str) -> dict:
    """两个材质的 u_TintColor：deepGlowMat=(1,1,1)、glowmat=(1,0.94,0.69)。"""
    out = {}
    for mat, a, b, c in re.findall(
            r"(deepGlowMat|glowmat):setVec3\(\"u_TintColor\", Amaz\.Vector3f\(([\d.]+), ([\d.]+), ([\d.]+)\)\)",
            lua):
        out[mat] = [float(a), float(b), float(c)]
    return out


def _scales(lua: str) -> dict:
    """setDeepGlowParams(mat, radius 表达式, intensity 表达式) → 两个系数。"""
    out = {}
    for mat, radius, intensity in re.findall(
            r"setDeepGlowParams\(self\.(deepGlowMat|glowmat), ([\w./ *]+), ([\w./ *]+)\)", lua):
        out[mat] = {"radius": _expr_scale(radius), "intensity": _expr_scale(intensity)}
    return out


def _expr_scale(expr: str) -> float:
    """'glowR1*1.0' → 1.0；'glowint1 * 0.55' → 0.55；'glowR/2' → 0.5；纯变量 → 1.0。"""
    match = re.search(r"[*/]\s*([\d.]+)\s*$", expr.strip())
    if not match:
        return 1.0
    return 1.0 / float(match.group(1)) if "/" in match.group(0) else float(match.group(1))


def read_shader_facts(pack: Path) -> dict:
    """maskDraw.frag / maskDraw1.frag / backDraw.* 里写死的数字（这些不是 uniform）。"""
    mask = read_text(pack, "xshader/maskDraw.frag")
    sweep = read_text(pack, "xshader/maskDraw1.frag")
    vert = read_text(pack, "xshader/backDraw.vert")
    frag = read_text(pack, "xshader/backDraw.frag")
    scale_x = float(_first(r"float scalex = ([\d.]+);", vert)[0])
    wide = float(_first(r"1\.3 \* ([\d.]+)", vert)[0])
    tall = float(_first(r"scalex\*([\d.]+)", vert)[0])
    centers = re.findall(r"centerscale = vec2\(([-\d.]+),\s*([-\d.]+)\);", frag)
    return {
        "mask_shrink": float(_first(r"uv1 \*= vec2\(1\.0/([\d.]+)", mask)[0]),
        "sweep_edge": float(_first(r"float edge = ([\d.]+);", sweep)[0]),
        "quad_scale": [1.3 * wide, scale_x * tall],
        "uv_scale": float(_first(r"uv0 \*= ([\d.]+);", vert)[0]),
        "seq_scale_div": float(_first(r"\)\s*/\s*([\d.]+)\s*;", frag)[0]),
        "scale_center": [float(centers[0][0]), float(centers[0][1])],
        "offset": _offset(frag),
    }


def _offset(frag: str) -> list[float]:
    """横排分支的 uv1.x += offsetfix / uv1.y -= offsetfiy（取第一个*赋值*，跳过 float 声明）。"""
    fix = float(re.search(r"(?<!float )offsetfix = ([-\d.]+);", frag).group(1))
    fiy = float(re.search(r"(?<!float )offsetfiy = ([-\d.]+);", frag).group(1))
    return [fix, fiy]


# ---------------------------------------------------------------- 其它文件
def png_info(path: Path) -> dict:
    """读 PNG 头：宽高/位深/颜色类型/有没有 alpha。不依赖任何图像库。

    这些序列帧不是普通 RGB/RGBA，而是**调色板 PNG**（color_type=3）：
    LZ 带 `tRNS`（有 alpha），WorldsMask 不带（纯 3 通道）。所以不能只看 color_type。
    """
    data = path.read_bytes()
    width, height, depth, color = struct.unpack(">IIBB", data[16:26])
    has_trns = b"tRNS" in _png_chunk_types(data)
    return {"width": width, "height": height, "bit_depth": depth, "color_type": color,
            "has_alpha": color in (4, 6) or has_trns}


def _png_chunk_types(data: bytes) -> list[bytes]:
    pos, types = 8, []
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        types.append(data[pos + 4:pos + 8])
        pos += 12 + length
    return types


def png_meta(pack: Path, rel: str) -> dict:
    """.png.meta 里的 innerAlphaPremul，决定颜色要不要预乘。"""
    return sr.records(pack / rel)[0]["fields"]


def sequence_files(pack: Path, lua_dir: str) -> list[Path]:
    return sorted((pack / lua_dir).glob("*.png"))


def pattern_from_lua(lua_path: str) -> str:
    """Lua 的 `WorldsMask_00%03d.png` → 配置用的 `WorldsMask_%05d.png`。

    文件名的实际宽度 = 前缀里写死的 0 的个数 + %0Nd 的 N（这个包是 2+3=5），
    直接抄 `%03d` 会去开 WorldsMask_000.png 这种不存在的文件。
    """
    name = lua_path.rsplit("/", 1)[-1]
    match = re.match(r"^(.*?)(0*)%0(\d+)d(\.\w+)$", name)
    if not match:
        raise ValueError(f"看不懂的序列路径格式：{lua_path}")
    base, zeros, width, ext = match.groups()
    return f"{base}%0{len(zeros) + int(width)}d{ext}"
