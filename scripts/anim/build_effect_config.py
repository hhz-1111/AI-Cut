"""从本机剪映效果包生成产品配置 config/text_effects.json（`--write` 才落盘）。

为什么要这个脚本：配置里的每个数都必须能在效果包文件里找到出处。手抄一次可以，
但剪映换版本、我们自己改参数的时候就对不上了，所以「读包 → 生成」必须可重跑。
复刻渲染器只读 config，不读剪映包。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import pack_reader as pr  # noqa: E402
import serialized_reader as sr  # noqa: E402

try:  # snow 由 snow-spec 单独维护；他的文件还没进仓库时先留占位，保证本脚本随时能跑
    import snow_pack_config  # type: ignore
except ImportError:  # pragma: no cover
    snow_pack_config = None

GOLD_ID = "7330561002922054196"
BLEND_NAMES = {(1, 7): "normal", (1, 1): "add", (5, 1): "screen"}
SNOW_PLACEHOLDER = "冰冻飘动等 snow-spec 的文档出来再补，先别写错的数据"


def material_files(pack: Path) -> dict:
    return {p.relative_to(pack).as_posix(): sr.material(p)
            for p in sorted(pack.rglob("*.material"))}


def rt_files(pack: Path) -> dict:
    return {p.relative_to(pack).as_posix(): sr.render_texture(p)
            for p in sorted(pack.rglob("*.rt"))}


def xshader_files(pack: Path) -> dict:
    return {p.relative_to(pack).as_posix(): sr.xshader_passes(p)
            for p in sorted(pack.rglob("*.xshader"))}


def scene_properties(pack: Path) -> dict:
    """main.scene 里 AnimScript 组件的 properties（材质/RT 的绑定关系）。"""
    for record in sr.records(pack / "main.scene"):
        props = _find_script_props(record["fields"].get("entities", []))
        if props:
            return {k: (sr.external_uri(v) if isinstance(v, (list, tuple)) else v)
                    for k, v in props.items()}
    raise ValueError("main.scene 里没找到 AnimScript 组件的 properties")


def _find_script_props(entities: list) -> dict | None:
    comps = [comp for entity in entities for comp in entity.get("components", [])]
    for comp in comps:
        props = comp.get("properties") if isinstance(comp, dict) else None
        if props and props.get("__scriptname"):
            return props
    return None


def text_mask_rt_kinds(passes: dict, materials: dict) -> dict:
    """textRT / CLRT 各自乘的是哪张遮罩：oriText.frag 用 u_maskTex（噪声），
    oriText1.frag 用 u_maskTex1（扫光）。"""
    ori = materials["material/oriText.material"]["texmap"]
    kinds = {}
    for p in passes["xshader/oriText.xshader"]:
        if "xshader/oriText1.frag" in p["shaders"]:
            kinds[p["rt"]] = "sweep_mask" if "u_maskTex1" in ori else "noise_mask"
        elif "xshader/oriText.frag" in p["shaders"]:
            kinds[p["rt"]] = "noise_mask"
    return kinds


def curves_for_config(aedata: dict) -> dict:
    """AEData.lua 的曲线 → 配置结构；Empty 只用来定帧范围（见 frame_range），不放进曲线表。"""
    all_frame = frame_range(aedata)["all_frame"]
    out = {}
    for name, segments in aedata.items():
        if name == "Empty":
            continue
        out[name] = {"all_frame": all_frame, "segments": [{
            "start": seg[1][0], "end": seg[1][1], "bezier": seg[0],
            "values": seg[2], "type": seg[3], "flag": seg[4]} for seg in segments]}
    return out


def frame_range(aedata: dict) -> dict:
    """all_frame = 所有曲线（含 Empty）的 max(止帧) - min(起帧)。"""
    starts = [seg[1][0] for segments in aedata.values() for seg in segments]
    ends = [seg[1][1] for segments in aedata.values() for seg in segments]
    return {"min_frame": min(starts), "max_frame": max(ends),
            "all_frame": max(ends) - min(starts)}


def glow_curve_use(script: dict) -> dict:
    """把 glowR/glowint/glowR1/glowint1 归类成 inner（白 tint）/ outer（金 tint）。"""
    use = script["curves"]
    return {
        "inner": {"radius_curve": use["glowR"], "intensity_curve": use["glowint"]},
        "outer": {"radius_curve": use["glowR1"], "intensity_curve": use["glowint1"]},
    }


def decay_frames(aedata: dict, use: dict) -> dict:
    """辉光衰减段的起止帧 = 用到的那几条曲线的帧区间（金粉包是 186..230）。"""
    names = [name for part in use.values() for name in part.values()]
    segs = [seg for name in names for seg in aedata[name]]
    return {"start": min(seg[1][0] for seg in segs), "end": max(seg[1][1] for seg in segs)}


def sequence_block(pack: Path, lua_dir: str, lua_path: str, name: str) -> dict:
    """序列帧：路径格式、帧数、尺寸/通道、是否预乘（都从磁盘文件和 meta 读）。"""
    files = pr.sequence_files(pack, lua_dir)
    info = pr.png_info(files[0])
    meta = pr.png_meta(pack, files[0].relative_to(pack).as_posix() + ".meta")
    return {
        "name": name,
        "pattern": pr.pattern_from_lua(lua_path),
        "lua_path": lua_path,
        "frames": len(files),
        "last_index": len(files) - 1,
        "premultiplied": bool(meta.get("innerAlphaPremul")) and info["has_alpha"],
        "size": [info["width"], info["height"]],
        "channels": 4 if info["has_alpha"] else 3,
    }


def build_sequences(pack: Path, script: dict) -> dict:
    return {"mask": sequence_block(pack, "seq/WorldsMask", script["kira"]["path"], "gold_mask"),
            "particles": sequence_block(pack, "seq/LZ", script["lz"]["path"], "gold")}


def build_glow(script: dict, aedata: dict, materials: dict, rts: dict,
               kinds: dict, props: dict) -> dict:
    use = glow_curve_use(script)
    gamma = materials["effects/deep_glow/MatAndShader/deepGlow.material"]["floatmap"]["u_gamma"]
    layers = {"outer": ("glowmat", "clrt", "sweep_mask"), "inner": ("deepGlowMat", "glowrt", "noise_mask")}
    out = {"gamma": round(float(gamma), 6),  # float32 存成 2.200000047683716，就是 2.2
           "radius_over_sigma": script["RadiusOverSigma"],
           "normalization_size": script["NormalizationSize"],
           "blur_rt_scale": rts["effects/deep_glow/rt/midRT1.rt"]["percent"][0]}
    for layer, (mat, scene_key, default) in layers.items():
        out[layer] = {"radius_curve": use[layer]["radius_curve"],
                      "intensity_curve": use[layer]["intensity_curve"],
                      "radius_scale": script["scales"][mat]["radius"],
                      "intensity_scale": script["scales"][mat]["intensity"],
                      "tint": script["tints"][mat],
                      "input": kinds.get(props[scene_key], default)}
    return out


def build_timeline(script: dict, aedata: dict) -> dict:
    decay = decay_frames(aedata, glow_curve_use(script))
    return {"all_frame": frame_range(aedata)["all_frame"],
            "progress_gain": script["progress_gain"],
            "tim_gain": script["tim_gain"],
            "mask_frame_gain": script["maxFrame"],
            "particle_frame_gain": script["maxFrame2"],
            "glow_decay_start_frame": decay["start"],
            "glow_decay_end_frame": decay["end"],
            "all_frame_curve": "Empty"}


def build_particles(facts: dict, passes: dict) -> dict:
    blend = passes["xshader/backDraw.xshader"][0]["blend"]
    return {"quad_scale": facts["quad_scale"], "uv_scale": facts["uv_scale"],
            "seq_scale_div": facts["seq_scale_div"],
            "scale_center": facts["scale_center"], "offset": facts["offset"],
            "blend": BLEND_NAMES.get((blend["src"], blend["dst"]), "screen")}


def build_gold(pack: Path) -> dict:
    script, aedata = pr.read_script(pack), pr.read_aedata(pack)
    facts = pr.read_shader_facts(pack)
    materials, rts, passes = material_files(pack), rt_files(pack), xshader_files(pack)
    props = scene_properties(pack)
    kinds = text_mask_rt_kinds(passes, materials)
    glow = build_glow(script, aedata, materials, rts, kinds, props)
    duration = str(float(pr.read_json(pack, "extra.json")["setting"]["animation_duration"]))
    return {
        "name": "金粉飘落",
        "package_id": GOLD_ID,
        "duration_sec": duration,
        "max_sec": duration,
        "content_tag": pr.read_json(pack, "content.json")["tag"],
        "runtime_version": pr.read_json(pack, "config.json")["version"],
        "sequences": build_sequences(pack, script),
        "timeline": build_timeline(script, aedata),
        "text_mask": {"shrink": facts["mask_shrink"], "edge": facts["sweep_edge"]},
        "glow": glow,
        "particles": build_particles(facts, passes),
        "curves": curves_for_config(aedata),
        "materials": materials,
        "rts": rts,
        "passes": passes,
    }


def snow_block() -> dict:
    """snow 条目由 snow_pack_config 生成。它还在写、或者自检不过，就先写占位——
    宁可让配置里少一块，也不能把没验证过的雪参数带进产品。"""
    snow = _build_verified_snow()
    return snow if snow is not None else {"_placeholder": SNOW_PLACEHOLDER}


def _build_verified_snow() -> dict | None:
    if snow_pack_config is None:
        return None
    try:
        snow = snow_pack_config.build_snow()
        problems = snow_pack_config.verify_snow(snow)
    except Exception as exc:  # noqa: BLE001 —— 别人 WIP 的模块，失败就降级
        print(f"警告：snow_pack_config 读包失败（{exc}），snow 先写占位", file=sys.stderr)
        return None
    if problems:
        print(f"警告：snow 自检 {len(problems)} 项不通过（{problems[0]}），snow 先写占位",
              file=sys.stderr)
        return None
    return snow


def load_existing(out: Path) -> dict:
    return json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}


def merge_existing(config: dict, existing: dict) -> dict:
    """别的效果（冰雪）由别人负责，重跑时别把人家写好的数据冲掉。"""
    for name, value in existing.get("effects", {}).items():
        if name not in config["effects"]:
            config["effects"][name] = value
    return config


def main() -> int:
    parser = argparse.ArgumentParser(description="从剪映效果包生成 config/text_effects.json")
    parser.add_argument("--out", default=str(REPO / "config" / "text_effects.json"))
    parser.add_argument("--cache-root", default=None, help="剪映 effect 缓存根目录")
    parser.add_argument("--write", action="store_true", help="真正写文件（不加只打印）")
    args = parser.parse_args()
    cache_root = Path(args.cache_root) if args.cache_root else None
    pack = pr.find_pack(GOLD_ID, cache_root)
    print(f"读效果包：{pack}")
    out = Path(args.out)
    existing = load_existing(out)
    config = {"version": 1,
              "effects": {"gold": build_gold(pack), "snow": snow_block()}}
    config = merge_existing(config, existing)
    text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    if not args.write:
        print(text[:2000] + "\n...（没加 --write，不落盘）")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = text.encode("utf-8")  # 中文一个字符 3 字节，len(text) 不是文件大小
    out.write_bytes(payload)
    print(f"写出 {out}（{len(payload)} 字节）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
