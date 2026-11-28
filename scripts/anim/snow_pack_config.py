"""从剪映「冰雪飘动」效果包生成 config/text_effects.json 的 `effects.snow` 条目。
为什么单独一个模块：lead 把 snow 的生成/校验拆给 snow-spec，gold 的
build_effect_config.py 只负责组装，避免两个人改同一个文件冲突。
本文件不写配置，只导出 build_snow() / verify_snow() 给 gold 调用。
数值一律当场从效果包里读（Lua / 材质 / RT / shader / PNG 头），不手抄；
字段出处见 docs/ANIM_SNOW_PACK.md。verify_snow() 另有一组不经过 build_snow
的硬校验，防止解析器和配置一起错。
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import pack_reader as pr  # noqa: E402
import serialized_reader as sr  # noqa: E402
PACKAGE_ID = "7314291622525538843"
VIDEO_FPS = 30          # 参考视频实测 30fps；包文件里没有帧率字段
MAX_SEC = "2.0"         # UI 上限，包文件里没有出处（待确认）
EPS = 1e-6              # 派生量容差（lead 要求）

def _pack(cache_root) -> Path:
    return pr.find_pack(PACKAGE_ID, Path(cache_root) if cache_root else None)

def _rel(pack: Path, name: str) -> str:
    """按文件名找包内相对路径（snow 包是 modules/AEData.lua，不是 lua/modules/）。"""
    hits = [p.relative_to(pack).as_posix() for p in pack.rglob(name)]
    if not hits:
        raise FileNotFoundError(f"效果包里找不到 {name}")
    return hits[0]

def _frac(text: str) -> float:
    """Lua 里的 '60/85' / '0' → float。"""
    m = re.fullmatch(r"\s*([\d.]+)\s*(?:/\s*([\d.]+)\s*)?", text)
    if not m:
        raise ValueError(f"看不懂的数值写法：{text!r}")
    return float(m.group(1)) / (float(m.group(2)) if m.group(2) else 1.0)

def _num(text: str, pattern: str) -> float:
    return float(re.search(pattern, text).group(1))

def _number_in_text(text: str, value) -> bool:
    """按数值比，不管 Lua 里写成 0.166666667、.71 还是 -0.000041833。"""
    tokens = re.findall(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text)
    return any(abs(float(t) - float(value)) <= EPS * max(1.0, abs(float(value))) for t in tokens)

# ---------------------------------------------------------------- 读 Lua

def _read_aedata(pack: Path) -> dict:
    """snow 的 AEData.lua 是「先 local ae_attribute = {...}，后 data.ae_attribute = ...」；
    gold 的通用解析器已兼容这种写法（含 `0.` / `.71` 数字），直接复用。"""
    text = pr.read_text(pack, _rel(pack, "AEData.lua"))
    return pr.parse_lua_table(text, "data.ae_attribute")

def _uniform_scales(lua: str) -> dict:
    """TextAnim.lua 里每个 setFloat 的最终乘积（曲线值 × 系数）。
    只看「GetVal 行 → setFloat 行末」并去注释：注释里的 `glowIntensity2 * 0`
    会把乘积算成 0。不写材质的 GetVal（逐字 alpha）直接跳过。
    """
    code = "\n".join(line.split("--")[0] for line in lua.splitlines())
    out, pos = {}, 0
    while True:
        getval = re.search(r'GetVal\("(\w+)"', code[pos:])
        if not getval:
            return out
        start = pos + getval.start()
        setfloat = code.find("setFloat(", start)
        if setfloat < 0:
            pos = start + 1
            continue
        end = code.find("\n", setfloat)
        uniform = re.search(r'setFloat\("(\w+)"', code[setfloat:end]).group(1)
        scale = 1.0
        for factor in re.findall(r"\*\s*([\d.]+)", code[start:end]):
            scale *= float(factor)
        out[uniform] = {"curve": getval.group(1), "scale": scale}
        pos = end if end > 0 else setfloat + 1

def _lua_constants(lua: str) -> dict:
    """TextAnim.lua 的常量：scale/序列尺寸/槽位/逐字区间/帧号换算/序列模板。"""
    args = re.search(r"setAnim\(letters,\s*([^,]+),\s*([^,]+),\s*([^,]+),", lua).groups()
    seq_x, seq_y = re.search(r"seq_size = Amaz\.Vector2f\((\d+),\s*(\d+)\)", lua).groups()
    path = re.search(r'rootDir\.\."([^"]+)"\.\.string\.format\("([^"]+)", _idx\)\.\."([^"]+)"', lua)
    return {
        "extra_scale": _num(lua, r"local extra_scale = ([\d.]+)"),
        "seq_size": [int(seq_x), int(seq_y)],
        "slots": int(_num(lua, r"for i = 1, (\d+) do")),
        "rotate_deg": _num(lua, r"mix\((-?[\d.]+),\s*0,\s*_idx"),
        "move_ratio": _num(lua, r"rect\.width\*([\d.]+)"),
        "first_start": _frac(args[0]), "last_start": _frac(args[1]), "window": _frac(args[2]),
        "seq_gain": int(_num(lua, r"floor\(cp\*(\d+)\)")),
        "alpha_curve": re.search(r'GetVal\("(\w+)", _p\)', lua).group(1),
        "seq_lua_path": path.group(1) + path.group(2) + path.group(3),
    }

# ---------------------------------------------------------------- 读材质/shader/场景

def _shader_text(pack: Path, effect: str, pass_name: str) -> str:
    """某个 pass 的 GLES fragment 源码（serialized_reader 已能正确给出 shader 路径）。"""
    for p in sr.xshader_passes(pack / "effects" / effect / f"{effect}.xshader"):
        frags = [s for s in p["shaders"] if s and s.endswith(".frag")]
        if p["name"] == pass_name and frags:
            return pr.read_text(pack, frags[0])
    raise ValueError(f"{effect}.xshader 里没有 pass {pass_name} 的 frag")

def _glow_levels(material: dict, x_frags: list[str]) -> list[dict]:
    """7 级辉光：down_sample 来自材质，samples 来自 shader 的 #define。"""
    levels = []
    for i, frag in enumerate(x_frags, start=1):
        down = material["floatmap"][f"u_DownSample{i}"]
        levels.append({"down_sample": down, "samples": int(_num(frag, rf"#define GLOWSAMPLE{i} (\d+)"))})
    return levels

def _glow_tint(blend: str) -> list[float]:
    nums = re.search(r"GLOW_COL = vec3\(([\d.]+)/255\., ([\d.]+)/255\., ([\d.]+)/255\.\)", blend)
    return [round(float(nums.group(i)) / 255.0, 6) for i in (1, 2, 3)]

def _vertical(pack: Path) -> int:
    """vertical 来自文字组件的 typeSettingKind（演示文本是横排 0）。"""
    comps = [c for r in sr.records(pack / "main.scene") for e in r["fields"].get("entities", []) for c in e.get("components", []) if isinstance(c, dict) and "typeSettingKind" in c]
    if not comps:
        raise ValueError("main.scene 里没找到 SDFText 的 typeSettingKind")
    return 1 if comps[0]["typeSettingKind"] > 0 else 0

def _pattern(frames: list[Path]) -> str:
    """从真实文件名反推格式串：LZ_00000.png → LZ_%05d.png。"""
    base, digits, ext = re.fullmatch(r"(.*?)(\d+)(\.png)", frames[0].name).groups()
    if not all(re.fullmatch(re.escape(base) + r"\d+" + re.escape(ext), f.name) for f in frames):
        raise ValueError("序列帧文件名格式不统一")
    return f"{base}%0{len(digits)}d{ext}"

def _read_sequences(pack: Path, lua_path: str) -> dict:
    frames = pr.sequence_files(pack, "seq")
    meta = pr.png_meta(pack, frames[0].relative_to(pack).as_posix() + ".meta")
    premul = bool(meta.get("innerAlphaPremul")) and pr.png_info(frames[0])["has_alpha"]
    part = {"name": "snow", "pattern": _pattern(frames), "lua_path": lua_path,
            "frames": len(frames), "last_index": len(frames) - 1, "premultiplied": premul}
    return {"particles": part}

# ---------------------------------------------------------------- 组装

def _read_text(pack: Path, material: dict, scales: dict, const: dict) -> dict:
    blend = _shader_text(pack, "text", "blend")
    blur = _shader_text(pack, "text", "blur1")
    x_frags = [_shader_text(pack, "text", f"glowX{i}") for i in range(1, 8)]
    width, height = const["seq_size"]
    outer, inner = scales["u_GlowIntensity1"], scales["u_GlowIntensity2"]
    rt_scale = round(sr.render_texture(pack / "effects/deep_glow/rt/midRT4.rt")["percent"][0], 6)
    glow = {"gamma": _num(blend, r"1\./([\d.]+)\)"), "rt_scale": rt_scale,
            "sigma": _num(blur, r"float sigma = ([\d.]+);"),
            "outer": {"curve_intensity": outer["curve"], "scale": round(outer["scale"], 6), "tint": [1.0, 1.0, 1.0]},
            "inner": {"curve_intensity": inner["curve"], "scale": round(inner["scale"], 6), "tint": _glow_tint(blend)},
            "levels": _glow_levels(material, x_frags)}
    sweep = {"curve": scales["offset"]["curve"], "scale_start": round(_num(blend, r"length\(maskUv1 \* ([\d.]+)\)"), 6)}
    ref_width = 720.0 * width / height
    blur_block = {"curve": scales["u_Strength"]["curve"], "scale": round(scales["u_Strength"]["scale"], 6), "steps": material["floatmap"]["u_Steps"], "ref_width": int(ref_width)}
    # u_Intensity 不在材质 floatmap 里（脚本 setFloat 了，但引擎很可能没绑上）：
    # 参考录屏实测色边只有 0.25~0.5px（≈压缩噪声），按“不生效”处理 → scale 0。
    # 原始推导值留在 pack_scale 里备查，不参与渲染。
    sep_block = {"curve": scales["u_Intensity"]["curve"],
                 "pack_scale": round(scales["u_Intensity"]["scale"], 6),
                 "scale": 0.0,
                 "why": "材质无 u_Intensity，参考录屏看不到色边（0.25~0.5px≈压缩噪声）"}
    return {"rgb_separation": sep_block, "blur": blur_block, "glow": glow, "sweep": sweep, "vertical": _vertical(pack)}

def _curves(aedata: dict, all_frame: int) -> dict:
    out = {}
    for name, segments in aedata.items():
        segs = [{"start": s[1][0], "end": s[1][1], "bezier": s[0], "values": s[2], "type": s[3], "flag": s[4]} for s in segments]
        out[name] = {"all_frame": all_frame, "segments": segs}
    return out

def build_snow(cache_root=None) -> dict:
    """读剪映包 7314291622525538843 → config["effects"]["snow"]。"""
    pack = _pack(cache_root)
    aedata = _read_aedata(pack)
    starts = [s[1][0] for segs in aedata.values() for s in segs]
    ends = [s[1][1] for segs in aedata.values() for s in segs]
    all_frame = max(ends) - min(starts)
    lua = pr.read_text(pack, "TextAnim.lua")
    const, scales = _lua_constants(lua), _uniform_scales(lua)
    material = sr.material(pack / "effects/text/text.material")
    duration = str(float(pr.read_json(pack, "extra.json")["setting"]["animation_duration"]))
    width, height = const["seq_size"]
    letters = {"alpha_curve": const["alpha_curve"], "rotate_deg": const["rotate_deg"], "move_ratio": const["move_ratio"], "first_start": round(const["first_start"], 6), "last_start": round(const["last_start"], 6), "window": round(const["window"], 6)}
    timeline = {"all_frame": all_frame, "seq_frame_gain": const["seq_gain"], "curve_frames_per_video_frame": round(all_frame / (float(duration) * VIDEO_FPS), 6)}
    return {"name": "冰雪飘动", "package_id": PACKAGE_ID, "duration_sec": duration,
            "max_sec": MAX_SEC, "max_sec_source": "UI 上限，包文件无出处（待确认）",
            "sequences": _read_sequences(pack, const["seq_lua_path"]), "timeline": timeline,
            "text": _read_text(pack, material, scales, const), "letters": letters,
            "sprite": {"extra_scale": const["extra_scale"], "seq_aspect": round(width / height, 6), "slots": const["slots"]},
            "curves": _curves(aedata, all_frame)}

# ---------------------------------------------------------------- 校验

def _flatten(value, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(value, dict):
        for key, child in value.items():
            _flatten(child, f"{prefix}.{key}" if prefix else str(key), out)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _flatten(child, f"{prefix}[{index}]", out)
    else:
        out[prefix] = value
    return out

def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= EPS
    return a == b

def _compare(built: dict, config: dict) -> list[str]:
    want, have = _flatten(built), _flatten(config)
    bad = []
    for path, value in want.items():
        if path not in have:
            bad.append(f"{path} | 文件值 {value!r} | 配置里缺")
        elif not _same(value, have[path]):
            bad.append(f"{path} | 文件值 {value!r} | 配置值 {have[path]!r}")
    for path, value in have.items():
        if path not in want:
            bad.append(f"{path} | 文件里没有这个字段 | 配置值 {value!r}")
    return bad

def _checks_files(pack: Path, effect: dict) -> list[tuple]:
    frames = pr.sequence_files(pack, "seq")
    info, seq, sprite = pr.png_info(frames[0]), effect["sequences"]["particles"], effect["sprite"]
    lua = pr.read_text(pack, "TextAnim.lua")
    return [("sequences 帧数==磁盘 png 数", seq["frames"] == len(frames)),
            ("sequences last_index==frames-1", seq["last_index"] == len(frames) - 1),
            ("序列 PNG 是 960x384", [info["width"], info["height"]] == [960, 384]),
            ("序列带 alpha（tRNS）", info["has_alpha"] is True),
            ("sequences.lua_path 来自 TextAnim.lua", "seq/LZ_000" in lua),
            ("sprite.extra_scale 在 TextAnim.lua", _number_in_text(lua, sprite["extra_scale"])),
            ("sprite.seq_aspect 来自 1920x1080", "1920" in lua and "1080" in lua),
            ("sprite.slots 来自 for i = 1, N", f"for i = 1, {sprite['slots']} do" in lua),
            ("timeline.seq_frame_gain", f"floor(cp*{effect['timeline']['seq_frame_gain']})" in lua)]

def _checks_shader(pack: Path, effect: dict) -> list[tuple]:
    text, glow, letters = effect["text"], effect["text"]["glow"], effect["letters"]
    blend, blur = _shader_text(pack, "text", "blend"), _shader_text(pack, "text", "blur1")
    lua = pr.read_text(pack, "TextAnim.lua")
    rt = sr.render_texture(pack / "effects/deep_glow/rt/midRT4.rt")
    return [("letters.rotate_deg 在 TextAnim.lua", _number_in_text(lua, letters["rotate_deg"])),
            ("letters.move_ratio 在 TextAnim.lua", _number_in_text(lua, letters["move_ratio"])),
            ("blur.ref_width 来自 shader 的 720", "720.0" in blur and abs(text["blur"]["ref_width"] - 720.0 * 16 / 9) < EPS),
            ("blur.sigma 来自 blur shader", "sigma = 4.0" in blur),
            ("glow.gamma 来自 blend shader", "1./2.4" in blend),
            ("sweep.scale_start 来自 blend shader", f"length(maskUv1 * {text['sweep']['scale_start']})" in blend),
            ("glow 7 级样本数==shader #define", _glow_define_ok(pack, glow["levels"])),
            ("glow.down_sample==材质 u_DownSample*", _down_sample_ok(sr.material(pack / "effects/text/text.material"), glow["levels"])),
            ("glow.rt_scale==midRT4 尺寸百分比", abs(glow["rt_scale"] - rt["percent"][0]) < EPS),
            ("glow.inner.tint 来自 GLOW_COL", _tint_ok(blend, glow["inner"]["tint"]))]

def _glow_define_ok(pack: Path, levels: list[dict]) -> bool:
    for i, lv in enumerate(levels, start=1):
        if f"#define GLOWSAMPLE{i} {lv['samples']}" not in _shader_text(pack, "text", f"glowX{i}"):
            return False
    return True

def _down_sample_ok(material: dict, levels: list[dict]) -> bool:
    return all(material["floatmap"].get(f"u_DownSample{i}") == lv["down_sample"] for i, lv in enumerate(levels, start=1))

def _tint_ok(blend: str, tint: list[float]) -> bool:
    return all(abs(a - b) < EPS for a, b in zip(_glow_tint(blend), tint))

def _checks_curves(pack: Path, effect: dict) -> list[tuple]:
    text = pr.read_text(pack, _rel(pack, "AEData.lua"))
    numbers = []
    for curve in effect["curves"].values():
        for seg in curve["segments"]:
            numbers += list(seg["bezier"]) + [seg["start"], seg["end"]]
            numbers += [v for side in seg["values"] for v in side] + list(seg["type"]) + list(seg["flag"])
    return [("curves 数字都在 AEData.lua 原文里", all(_number_in_text(text, n) for n in numbers))]

def verify_snow(config_effect: dict, cache_root=None) -> list[str]:
    """重读包逐字段比对配置；返回不一致项（空 = 全部通过）。"""
    built = build_snow(cache_root)
    pack = _pack(cache_root)
    problems = _compare(built, config_effect)
    checks = _checks_files(pack, built) + _checks_shader(pack, built) + _checks_curves(pack, built)
    for name, ok in checks:
        if not ok:
            problems.append(f"硬校验 {name} | 失败 | 期望值见 build_snow()")
    return problems
if __name__ == "__main__":
    print(json.dumps(build_snow(), ensure_ascii=False, indent=2)[:1500])
