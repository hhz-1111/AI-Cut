"""校验 config/text_effects.json 里的每个参数确实来自剪映效果包。

为什么要有这个：配置进 git 之后就跟效果包脱钩了，谁手动改了配置、或者剪映换了版本，
都得能一眼看出来。所以这里做两件事：
  1) 用 build_effect_config 重新读包 → 和配置逐字段比；
  2) 几条不经过解析器的硬校验（数文件个数、读 PNG 头、在 Lua 原文里找数字），
     防止「解析器和配置一起错」。
不一致就打印「字段/文件值/配置值」并 exit 1。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import build_effect_config as builder  # noqa: E402
import pack_reader as pr  # noqa: E402

EPS = 1e-9


def flatten(value, prefix="", out=None):
    """嵌套 dict/list → {点分路径: 叶子值}；列表按下标展开。"""
    out = {} if out is None else out
    if isinstance(value, dict):
        for key, child in value.items():
            flatten(child, f"{prefix}.{key}" if prefix else str(key), out)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            flatten(child, f"{prefix}[{index}]", out)
    else:
        out[prefix] = value
    return out


def same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= EPS * max(1.0, abs(float(a)))
    return a == b


def compare(built: dict, config: dict):
    """两个方向都比：文件读出来的每个字段配置里要有，配置里也不许有文件没有的字段。"""
    file_leaves, conf_leaves = flatten(built), flatten(config)
    matched, missing, extra = 0, [], []
    for path, want in file_leaves.items():
        if path not in conf_leaves:
            missing.append((path, want, "<配置里缺>"))
        elif same(want, conf_leaves[path]):
            matched += 1
        else:
            missing.append((path, want, conf_leaves[path]))
    for path, have in conf_leaves.items():
        if path not in file_leaves:
            extra.append((path, "<文件里没有>", have))
    return matched, missing, extra


def check_sequence_files(pack: Path, effect: dict) -> list[tuple]:
    """序列帧个数/尺寸/通道：数目录 + 读 PNG 头（不经过 .seq 解析）。"""
    checks = []
    dirs = {"mask": "seq/WorldsMask", "particles": "seq/LZ"}
    for key, rel in dirs.items():
        seq = effect["sequences"][key]
        files = pr.sequence_files(pack, rel)
        info = pr.png_info(files[0])
        checks.append((f"sequences.{key}.frames==磁盘 png 数 {len(files)}",
                       seq["frames"] == len(files), seq["frames"]))
        checks.append((f"sequences.{key}.size==PNG 头 {info['width']}x{info['height']}",
                       seq["size"] == [info["width"], info["height"]], seq["size"]))
        checks.append((f"sequences.{key}.channels==PNG 头", seq["channels"] ==
                       (4 if info["has_alpha"] else 3), seq["channels"]))
        checks.append((f"sequences.{key}.last_index==frames-1",
                       seq["last_index"] == seq["frames"] - 1, seq["last_index"]))
    return checks


def check_lua_literals(pack: Path, effect: dict) -> list[tuple]:
    """关键数字必须在 Lua/shader 原文里出现（防止解析器读错位置）。"""
    lua = pr.read_text(pack, "lua/AnimScript.lua")
    aedata = pr.read_text(pack, "lua/modules/AEData.lua")
    mask = pr.read_text(pack, "xshader/maskDraw.frag")
    sweep = pr.read_text(pack, "xshader/maskDraw1.frag")
    glow, particles = effect["glow"], effect["particles"]
    checks = [
        ("glow.outer.tint 在 AnimScript.lua", _all_in(lua, glow["outer"]["tint"]),
         glow["outer"]["tint"]),
        ("glow.inner.tint 在 AnimScript.lua", _all_in(lua, glow["inner"]["tint"]),
         glow["inner"]["tint"]),
        ("glow.outer.intensity_scale 在 Lua", _in_lua(lua, glow["outer"]["intensity_scale"]),
         glow["outer"]["intensity_scale"]),
        ("glow.outer.radius_scale 在 Lua", _in_lua(lua, glow["outer"]["radius_scale"]),
         glow["outer"]["radius_scale"]),
        ("timeline.progress_gain 在 Lua", _in_lua(lua, effect["timeline"]["progress_gain"]),
         effect["timeline"]["progress_gain"]),
        ("timeline.tim_gain 在 Lua", _in_lua(lua, effect["timeline"]["tim_gain"]),
         effect["timeline"]["tim_gain"]),
        ("particles.quad_scale 在 backDraw.vert", _in_quad(pack, particles["quad_scale"]),
         particles["quad_scale"]),
        ("particles.uv_scale 在 backDraw.vert",
         _in_text(pack, "xshader/backDraw.vert", f"uv0 *= {particles['uv_scale']};"),
         particles["uv_scale"]),
        ("text_mask.shrink 在 maskDraw.frag",
         f"1.0/{effect['text_mask']['shrink']}" in mask, effect["text_mask"]["shrink"]),
        ("text_mask.edge 在 maskDraw1.frag",
         f"float edge = {effect['text_mask']['edge']};" in sweep, effect["text_mask"]["edge"]),
        ("curves 的 from/to 数字在 AEData.lua", _curve_numbers_ok(aedata, effect["curves"]),
         "全部曲线数字"),
    ]
    return checks


def _in_lua(lua: str, value) -> bool:
    return any(token in lua for token in _variants(value))


def _all_in(text: str, values) -> bool:
    return all(any(v in text for v in _variants(value)) for value in values)


def _variants(value) -> list[str]:
    """数字可能有 0.166666667 / 174 / 174.0 几种写法，都给出来。"""
    if isinstance(value, (int, float)):
        number = float(value)
        out = [repr(number)]
        if number == int(number):
            out += [str(int(number)), f"{int(number)}.0"]
        return out
    return [str(value)]


def _in_quad(pack: Path, quad) -> bool:
    vert = pr.read_text(pack, "xshader/backDraw.vert")
    return "1.3" in vert and "10.0" in vert and abs(quad[0] / quad[1] - 1.3) < 1e-9


def _in_text(pack: Path, rel: str, needle: str) -> bool:
    return needle in pr.read_text(pack, rel)


def _curve_numbers_ok(aedata_text: str, curves: dict) -> bool:
    segs = [seg for curve in curves.values() for seg in curve["segments"]]
    numbers = [n for seg in segs for n in _segment_numbers(seg)]
    return all(any(v in aedata_text for v in _variants(n)) for n in numbers)


def _segment_numbers(seg: dict) -> list:
    """一段曲线里所有该在 AEData.lua 原文出现的数字。"""
    values = [n for side in seg["values"] for n in side]
    return list(seg["bezier"]) + [seg["start"], seg["end"]] + values + list(seg["type"]) + list(seg["flag"])


def snow_ready(config: dict) -> bool:
    snow = config["effects"].get("snow")
    return bool(builder.snow_pack_config is not None and snow and "_placeholder" not in snow)


def check_snow(config: dict, cache_root) -> list[str]:
    """snow 条目由 snow_pack_config 自己校验；它的文件还没进来时就跳过。"""
    if not snow_ready(config):
        return []
    try:
        return builder.snow_pack_config.verify_snow(config["effects"]["snow"], cache_root)
    except Exception as exc:  # noqa: BLE001 —— 别人 WIP 的模块，报成不一致项而不是崩掉
        return [f"verify_snow 抛错：{exc}"]


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 text_effects.json 是否与效果包一致")
    parser.add_argument("--config", default=str(REPO / "config" / "text_effects.json"))
    parser.add_argument("--cache-root", default=None)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    pack = pr.find_pack(builder.GOLD_ID, Path(args.cache_root) if args.cache_root else None)
    print(f"读效果包：{pack}\n比对配置：{args.config}\n")
    built = builder.build_gold(pack)
    matched, mismatches, extra = compare(built, config["effects"]["gold"])
    mismatches += [(path, "<文件里没有>", value) for path, _, value in extra]
    checks = check_sequence_files(pack, built) + check_lua_literals(pack, built)
    passed = matched + sum(1 for _, ok, _ in checks if ok)
    for name, ok, value in checks:
        if not ok:
            mismatches.append((name, value, "硬校验不通过"))
    snow_lines = check_snow(config, Path(args.cache_root) if args.cache_root else None)
    if mismatches or snow_lines:
        print(f"不一致 {len(mismatches) + len(snow_lines)} 项（字段 | 文件值/期望 | 配置值）：")
        for path, file_value, conf_value in mismatches[:60]:
            print(f"  {path} | {file_value} | {conf_value}")
        for line in snow_lines[:60]:
            print(f"  [snow] {line}")
        print(f"\n通过 {passed} 项，失败 {len(mismatches) + len(snow_lines)} 项")
        return 1
    print(f"通过 {passed} 项（结构化比对 {matched} + 硬校验 {len(checks)}），失败 0 项")
    print("snow 条目：" + ("已校验（0 处不一致）" if snow_ready(config)
                          else "跳过（snow_pack_config 未就位，或配置里还是占位）"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
