"""把三套新花字的效果包参数写成 `config/huazi_styles.json` 的条目。

参数全部从剪映效果包读（不手抄）；颜色按"文字色 + HSB 偏移"的规则先算成 #RRGGBB，
贴图复制到 texture_root/huazi/（剪映素材不进 git）。

用法：
    .venv\\Scripts\\python.exe scripts\\huazi\\build_style_config.py [--write]

不带 --write 只打印将写入的 JSON；带 --write 合并进配置（已有的同名 id 会被替换）。
"""

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pack_inventory as inventory  # noqa: E402

CONFIG = ROOT / "config/huazi_styles.json"
TEXTURE_ROOT = ROOT / "workspace/assets/jianying_textures"
CACHE = inventory.CACHE
#: 沿用蓝底那套标定出来的换算比例（SDF 单位、offset 单位对字号的比例）
UNIT_RATIO = 1.006
OFFSET_RATIO = 1.021
STYLES = (
    ("red3d", "土酷红色立体渐变", "6927160144425913615",
     "3acab9a5b9d546f972186855decdc20a"),
    ("orange_crack", "橙黄渐变裂纹", "6896138254819544334",
     "da2e2ea10eafb31a305b6cc9066cd49b"),
    ("crack", "综艺-裂缝", "7127838730483748132",
     "1382f710eba23ce5baa7ca98741f4581"),
)
#: 包里的贴图 → 本地贴图文件名（key 是资源 id；.texture 是私有容器，要提内部 PNG）
TEXTURES = {
    "6927160144425913615": {"texture/lieheng.png": ("huazi_red3d_gloss.png", False)},
    "6896138254819544334": {"texture/lw3.texture": ("huazi_orange_crack.png", True)},
    "7127838730483748132": {"image/5-2.png": ("huazi_crack_scratch.png", False)},
}


def local_texture(resource_id: str, relative: str | None) -> str | None:
    entry = TEXTURES.get(resource_id, {}).get(relative or "")
    return "huazi/" + entry[0] if entry else None


def color_of(slot: dict, text_color) -> str | None:
    if not isinstance(slot, dict):
        return None
    if slot.get("change"):
        value = inventory.hsb_color(text_color, slot.get("hsbOffset") or [0, 0, 0])
        return value["hex"]
    color = slot.get("color") or []
    if len(color) < 3:
        return None
    return "#%02X%02X%02X" % tuple(round(float(channel) * 255) for channel in color[:3])


def gradient_config(raw: dict, text_color) -> dict:
    colors, percents = [], []
    for name in ("color1", "color2", "color3"):
        slot = raw.get(name)
        hex_color = color_of(slot, text_color)
        if hex_color is None:
            continue
        colors.append(hex_color)
        percents.append(round(float(slot.get("percent") or 0.0), 4))
    controls = [round(float(raw[key]), 4) for key in ("percent1_2", "percent2_3")
                if float(raw.get(key) or 0) > 1e-4]
    return {"colors": colors, "percents": percents, "controls": controls,
            "angle": round(float(raw.get("angle") or 0.0), 3)}


def layer_config(layer: dict, text_color, resource_id: str) -> dict:
    has_fill = isinstance(layer.get("grad"), dict)
    outlines = []
    for index in (1, 2, 3):
        raw = layer.get(f"outline{index}Grad")
        if isinstance(raw, dict):
            outlines.append({"scale": round(float(raw.get("scale") or 0.0), 4),
                             "gradient": gradient_config(raw, text_color)})
    config = {
        "scale": round(float((layer.get("grad") or {}).get("scale") or 0.0), 4),
        "offset": [round(float(value), 4) for value in layer.get("offset") or (0, 0)],
        "color": "#000000",
        "smoothing": round(float(layer.get("smoothing") or 0.0), 4),
        "fill": has_fill,
        "inner_shadow": bool(layer.get("innerShadowEnabled")),
        "texture_level": int(layer.get("textureLevel") or 0),
    }
    if has_fill:
        config["gradient"] = gradient_config(layer["grad"], text_color)
    if outlines:
        config["outlines"] = outlines
    texture = layer.get("texture")
    name = texture[4] if isinstance(texture, list) and len(texture) >= 5 else None
    local = local_texture(resource_id, name)
    if local:
        config["texture"] = local
    return config


def layer_depth(layer: dict) -> float:
    """排序用：这一层"主色"的外扩量，大的先画（在下面）。

    只有描边没有主色的层（比如第一套的白描边层）用第一条描边的外扩当深度，
    否则它会被排到最上面，把主色盖住。
    """
    grad = layer.get("grad")
    if isinstance(grad, dict):
        return float(grad.get("scale") or 0.0)
    for index in (1, 2, 3):
        raw = layer.get(f"outline{index}Grad")
        if isinstance(raw, dict):
            return float(raw.get("scale") or 0.0)
    return 0.0


def copy_textures(pack: Path, resource_id: str) -> None:
    folder = TEXTURE_ROOT / "huazi"
    folder.mkdir(parents=True, exist_ok=True)
    for relative, (target, embedded) in TEXTURES.get(resource_id, {}).items():
        source = pack / relative
        if not source.is_file():
            continue
        destination = folder / target
        if not embedded:
            shutil.copy2(source, destination)
            continue
        data = source.read_bytes()
        start = data.find(b"\x89PNG")
        if start >= 0:
            destination.write_bytes(data[start:])


#: 拿基准帧标出来的"近似参数"（不是剪映文件里的值，是自己补的逼近项）。
#: key = (样式 id, 层在配置里的下标)；特殊键：
#:   scale_factor / outline_factor / offset_factor：该层主色外扩、所有描边、位移各乘一个系数
#:   gradient_controls：覆盖渐变的过渡中心（引擎的 _ControlPercent 语义）
CALIBRATION: dict[tuple[str, int], dict] = {
    ("red3d", 0): {"scale_factor": 0.978, "offset_factor": 1.2},
    ("red3d", 1): {"outline_factor": 1.16},
    ("red3d", 3): {"texture_scale": 0.45, "texture_rotate": -8.0},
    ("orange_crack", 0): {"unit_ratio": 1.0},
    ("orange_crack", 1): {"outline_factor": 1.1},
    # 裂缝：参考帧顶部没这么红、渐变过渡更靠下，按"颜色随高度变化"拟合出来
    ("crack", 1): {"gradient_percents": [0.0, 0.82], "gradient_controls": [0.82]},
}


#: 样式级标定（整行共用、不是某一层的参数）
#: gradient_span / gradient_offset：墨迹在字形框里占的区间（引擎的字形四边形比墨迹高，
#: 上留白更多；拿参考帧"颜色随高度变化"拟合出来的，见 docs/HUAZI_NEW_STYLES.md §4）
STYLE_CALIBRATION: dict[str, dict] = {
    "red3d": {"gradient_span": 0.30, "gradient_offset": 0.10,
              "texture_offsets": [[0.10, 0.20], [0.45, 0.10],
                                  [0.70, 0.30], [0.20, 0.60]]},
    "orange_crack": {"gradient_span": 0.70, "gradient_offset": 0.28,
                     # 参考帧每个字的裂痕位置不同（引擎每字随机 uv）；不设偏移会变成
                     # 每个字都固定在同一条竖纹上（用户反馈过）
                     "texture_offsets": [[0.10, 0.00], [0.45, 0.15],
                                         [0.70, 0.05], [0.25, -0.15]]},
    # 裂缝：参考帧顶部没那么红、过渡更靠下；每字贴图偏移让裂纹落在原版位置
    "crack": {"gradient_span": 0.65, "gradient_offset": 0.15,
              "texture_offsets": [[-0.5, -0.35], [0.35, 0.0],
                                  [0.0, 0.0], [-0.2, -0.35]]},
}


def apply_calibration(layer: dict, overrides: dict) -> None:
    """把标定系数落到生成出来的层参数上。"""
    for key, value in overrides.items():
        if key == "scale_factor":
            layer["scale"] = round(float(layer["scale"]) * value, 4)
        elif key == "outline_factor":
            for outline in layer.get("outlines", []):
                outline["scale"] = round(float(outline["scale"]) * value, 4)
        elif key == "offset_factor":
            layer["offset"] = [round(float(part) * value, 4) for part in layer["offset"]]
        elif key == "gradient_controls":
            if layer.get("gradient"):
                layer["gradient"]["controls"] = value
        elif key == "gradient_percents":
            if layer.get("gradient"):
                layer["gradient"]["percents"] = value
        else:
            layer[key] = value


def style_config(key: str, name: str, resource_id: str, sub: str) -> dict:
    pack = CACHE / resource_id / sub
    copy_textures(pack, resource_id)
    records = inventory.container_json(pack / "effect.prefab")
    params = next(inventory.find({"records": records}, "effectTextParam"))
    text_color = params.get("textColor") or [1, 1, 1, 1]
    ordered = sorted(range(len(params.get("effectLayers") or [])),
                     key=lambda index: (-layer_depth(params["effectLayers"][index]), index))
    layers = [layer_config(params["effectLayers"][index], text_color, resource_id)
              for index in ordered]
    unit_ratio = UNIT_RATIO
    for index, layer in enumerate(layers):
        overrides = dict(CALIBRATION.get((key, index), {}))
        if "unit_ratio" in overrides:
            unit_ratio = float(overrides.pop("unit_ratio"))
        apply_calibration(layer, overrides)
    return {
        "id": key,
        "name": name,
        "kind": "sdf",
        "font": "特黑体",
        "note": (f"剪映资源 id {resource_id}；参数由 scripts/huazi/build_style_config.py 从效果包生成"
                 f"（对照表见 docs/HUAZI_NEW_STYLES.md）。层已按 scale 从大到小排成"
                 f"「先画的在下面」。unit_ratio/offset_ratio 暂沿用蓝底标定值。"),
        "sdf": {"unit_ratio": unit_ratio, "offset_ratio": OFFSET_RATIO,
                "gradient_span": STYLE_CALIBRATION.get(key, {}).get("gradient_span", 1.0),
                "gradient_offset": STYLE_CALIBRATION.get(key, {}).get(
                    "gradient_offset", 0.0),
                "texture_offsets": STYLE_CALIBRATION.get(key, {}).get(
                    "texture_offsets", []),
                "layers": layers},
    }


def main(argv: list[str]) -> int:
    styles = [style_config(*item) for item in STYLES]
    if "--write" not in argv:
        print(json.dumps(styles, ensure_ascii=False, indent=2))
        return 0
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    existing = {style["id"]: style for style in data.get("styles", [])}
    for style in styles:
        existing[style["id"]] = style
    order = [style["id"] for style in data.get("styles", [])]
    for style in styles:
        if style["id"] not in order:
            order.append(style["id"])
    data["styles"] = [existing[style_id] for style_id in order]
    CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("写入", CONFIG, "共", len(data["styles"]), "套样式；贴图在", TEXTURE_ROOT / "huazi")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
