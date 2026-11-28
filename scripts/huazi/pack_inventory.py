"""三套新花字的完整参数清单（生成 docs/HUAZI_NEW_STYLES.md）。

原则：**参数逐项从剪映效果包读，不手抄、不省略**。这个脚本可重跑，
以后效果包更新或要加新花字，改 PACKS 再跑一次即可。

用法：
    .venv\\Scripts\\python.exe scripts\\huazi\\pack_inventory.py
"""

import colorsys
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import amg_serialized as amg  # noqa: E402

CACHE = Path.home() / "AppData/Local/JianyingPro/User Data/Cache/artistEffect"
DICT_BINARY = Path(r"D:\JianyingPro\11.6.0.14552\cccreator.dll")
DRAFT = Path(r"D:\JianyingPro Drafts\11月2日 (1)")
OUT_MD = ROOT / "docs/HUAZI_NEW_STYLES.md"
WORK = ROOT / "workspace/reports/huazi/new_styles"
PACKS = {
    "red3d": ("6927160144425913615", "土酷红色立体渐变花字",
              "3acab9a5b9d546f972186855decdc20a"),
    "orange": ("6896138254819544334", "橙黄渐变裂纹花字",
               "da2e2ea10eafb31a305b6cc9066cd49b"),
    "crack": ("7127838730483748132", "综艺-裂缝花字",
              "1382f710eba23ce5baa7ca98741f4581"),
}
FEATURES = ["COLOR2", "COLOR3", "LINEAR", "INLINE1", "INLINE1COLOR2", "INLINE1COLOR3",
            "INLINE1LINEAR", "OUTLINE1", "OUTLINE1COLOR2", "OUTLINE1COLOR3",
            "OUTLINE1LINEAR", "OUTLINE2", "OUTLINE2COLOR2", "OUTLINE2COLOR3",
            "OUTLINE2LINEAR", "OUTLINE3", "OUTLINE3COLOR2", "OUTLINE3COLOR3",
            "OUTLINE3LINEAR", "TEXTURE_LEVEL", "INNERSHADOW", "BLUR"]
NAMES = amg.build_dictionary(DICT_BINARY)


def find(node, key):
    if isinstance(node, dict):
        for name, child in node.items():
            if name == key:
                yield child
            yield from find(child, key)
    elif isinstance(node, list):
        for child in node:
            yield from find(child, key)


def plain(value):
    if isinstance(value, list):
        if value and all(isinstance(item, tuple) and len(item) == 2 for item in value):
            result = {}
            for name, child in value:
                key = NAMES.get(name, hex(name)) if isinstance(name, int) else str(name)
                result[str(key)] = plain(child)
            return result
        return [plain(item) for item in value]
    if isinstance(value, tuple):
        return [plain(item) for item in value]
    return value


def container_json(path: Path) -> list[dict]:
    rows = []
    for record in amg.container(path.read_bytes()):
        type_name, version, fields = amg.parse_record(record, NAMES)
        rows.append({"id": record["id"], "type": type_name, "version": version,
                     "fields": plain(fields)})
    return rows


def read_text(path: Path) -> str:
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    return data.decode("utf-8", "replace")


def shader_summary(pack: Path) -> dict:
    """xshader 在这版剪映里是序列化二进制：从字符串表里找启用的宏。"""
    raw = read_text(pack / "xshader" / "effect.xshader")
    enabled = [name for name in FEATURES if name in raw]
    frag = read_text(pack / "xshader" / "effect.frag")
    uniforms = sorted(set(re.findall(r"uniform\s+\w+\s+(\w+)\s*;", frag)))
    return {"enabled_features": enabled,
            "frag_md5": hashlib.md5(frag.encode()).hexdigest()[:12],
            "frag_bytes": len(frag.encode()),
            "uniforms": uniforms}


def hsb_color(text_color, hsb_offset):
    """剪映换色规则：change=true 的颜色 = 文字色加 HSB 偏移。"""
    red, green, blue = text_color[:3]
    hue, sat, val = colorsys.rgb_to_hsv(red, green, blue)
    hue = (hue + hsb_offset[0] / 360.0) % 1.0
    sat = min(max(sat + hsb_offset[1], 0.0), 1.0)
    val = min(max(val + hsb_offset[2], 0.0), 1.0)
    rgb = colorsys.hsv_to_rgb(hue, sat, val)
    return {"rgb": [round(value, 4) for value in rgb],
            "hex": "#%02X%02X%02X" % tuple(round(value * 255) for value in rgb)}


def color_slots(layer: dict, text_color) -> dict:
    """把一层里所有颜色槽列出来：存的值 + 换色后的实际颜色。"""
    result = {}
    for field in ("grad", "outline1Grad", "outline2Grad", "outline3Grad", "inline1Grad"):
        node = layer.get(field)
        if not isinstance(node, dict):
            continue
        slots = {}
        for slot in ("color1", "color2", "color3"):
            color = node.get(slot)
            if not isinstance(color, dict):
                continue
            item = {"stored": [round(float(x), 4) for x in color.get("color", [])],
                    "change": color.get("change"),
                    "hsbOffset": color.get("hsbOffset"),
                    "percent": color.get("percent")}
            if color.get("change") and text_color:
                item["actual"] = hsb_color(text_color, color.get("hsbOffset") or [0, 0, 0])
            slots[slot] = item
        result[field] = {"scale": node.get("scale"), "angle": node.get("angle"),
                         "percent1_2": node.get("percent1_2"),
                         "percent2_3": node.get("percent2_3"),
                         "linear": node.get("linear"), "slots": slots}
    return result


def extract_assets(pack: Path, work: Path) -> list[dict]:
    """把贴图按包内相对路径复制到 work（渲染器按同样的相对路径找贴图）。

    `.texture` 是引擎私有容器，里面内嵌 PNG；解出来另存一份同名 .png。
    """
    import cv2
    import numpy as np
    rows = []
    for path in sorted(pack.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".png", ".jpg", ".texture"):
            continue
        rel = str(path.relative_to(pack)).replace("\\", "/")
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        buffer = np.fromfile(str(path), dtype=np.uint8)
        image = cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)
        if image is None:
            start = buffer.tobytes().find(b"\x89PNG")
            if start < 0:
                rows.append({"file": rel, "bytes": len(buffer), "note": "未知二进制"})
                continue
            image = cv2.imdecode(np.frombuffer(buffer[start:].tobytes(), np.uint8),
                                 cv2.IMREAD_UNCHANGED)
            (work / (rel + ".png")).write_bytes(buffer[start:].tobytes())
        rows.append({"file": rel, "bytes": len(buffer),
                     "shape": list(image.shape) if image is not None else None,
                     "rgb_mean": [round(float(x), 1) for x in
                                  image[:, :, :3].reshape(-1, 3).mean(axis=0)]
                     if image is not None and image.ndim == 3 else None,
                     "alpha_mean": round(float(image[:, :, 3].mean()), 1)
                     if image is not None and image.ndim == 3 and image.shape[2] == 4 else None})
    return rows


def layer_rows(params: dict, text_color) -> list[dict]:
    rows = []
    for index, layer in enumerate(params.get("effectLayers") or []):
        row = {"index": index + 1,
               "smoothing": layer.get("smoothing"),
               "offset": layer.get("offset"),
               "innerShadowEnabled": layer.get("innerShadowEnabled"),
               "textureLevel": layer.get("textureLevel"),
               "texture": layer.get("texture"),
               "colors": color_slots(layer, text_color)}
        rows.append(row)
    return rows


def style_section(key: str, resource_id: str, name: str, sub: str, work: Path) -> dict:
    pack = CACHE / resource_id / sub
    prefab = container_json(pack / "effect.prefab")
    params = next(find({"records": prefab}, "effectTextParam"))
    text_color = [round(float(x), 4) for x in params.get("textColor") or []]
    return {
        "key": key, "name": name, "resource_id": resource_id,
        "pack": str(pack),
        "default_text": next(find({"records": prefab}, "str"), None),
        "font_size": next(find({"records": prefab}, "fontSize"), None),
        "text_color": text_color,
        "outline_max_width": params.get("outlineMaxWidth"),
        "random_grid_size": params.get("randomGridSize"),
        "shader": shader_summary(pack),
        "layers": layer_rows(params, text_color),
        "assets": extract_assets(pack, work),
        "prefab_json": str(work / "effect_prefab.json"),
    }


def md_for(styles: list[dict]) -> str:
    lines = [
        "# 三套新花字的完整参数清单（从剪映效果包读出）",
        "",
        "> 本文由 `scripts/huazi/pack_inventory.py` 生成，**参数逐项来自剪映文件，没有手抄、没有省略**。",
        "> 重跑：`.venv\\Scripts\\python.exe scripts\\huazi\\pack_inventory.py`",
        f"> 来源草稿：`{DRAFT}`（草稿名「11月2日 (1)」）。",
        "",
        "## 0. 怎么读出来的",
        "",
        "1. 草稿 `draft_content.json` 是加密的，用 `server.infra.jianying.draft_reader.decrypt_draft` 解开；",
        "   三个文字素材的 `styles[0].effectStyle.id` 就是下面三个花字资源 id。",
        "2. 资源包在 `%LOCALAPPDATA%\\JianyingPro\\User Data\\Cache\\artistEffect\\<id>\\<hash>\\`；",
        "   `effect.prefab` / `main.scene` 是 `%SerializedFormat%@` 序列化容器，字段名从 `cccreator.dll` 的字符串表还原。",
        "3. 这版剪映的 `effect.xshader` 是**序列化二进制**（不再是 YAML），宏从字符串表里读；",
        "   `effect.frag` 仍是明文 GLSL。",
        "",
        "## 1. 颜色规则（三套都靠它）",
        "",
        "`change: true` 的颜色槽**不是**用 `color` 里存的值，而是：",
        "",
        "```",
        "实际颜色 = HSV(文字色 textColor) 的 H 加 hsbOffset[0] 度、S 加 hsbOffset[1]、V 加 hsbOffset[2]",
        "change: false 的槽才用 color 里存的值",
        "```",
        "",
        "下面每个颜色槽都给出了 `stored`（文件里存的）和 `actual`（按这条规则算出来的实际颜色）。",
        "",
    ]
    for style in styles:
        lines += [
            f"## {style['name']}（`{style['key']}`）",
            "",
            f"- 资源 id：`{style['resource_id']}`",
            f"- 包路径：`{style['pack']}`",
            f"- 包内默认文本：`{style['default_text']}`，字号 {style['font_size']}",
            f"- 文字色 textColor：`{style['text_color']}`",
            f"- outlineMaxWidth：{style['outline_max_width']}；randomGridSize：{style['random_grid_size']}",
            f"- 完整 prefab 解包：`{style['prefab_json']}`",
            "",
            "### 着色器启用的特性",
            "",
            "宏：" + "、".join(style["shader"]["enabled_features"]),
            "",
            f"`effect.frag` md5 `{style['shader']['frag_md5']}`，{style['shader']['frag_bytes']} 字节；"
            f"uniform 共 {len(style['shader']['uniforms'])} 个：",
            "",
            "```",
            ", ".join(style["shader"]["uniforms"]),
            "```",
            "",
            "### 图层参数（按数组顺序，列表第一个画在最上面，渲染时倒序）",
            "",
        ]
        for layer in style["layers"]:
            lines.append(f"#### 第 {layer['index']} 层")
            lines.append("")
            lines.append(f"- textureLevel：{layer['textureLevel']}；"
                         f"innerShadowEnabled：{layer['innerShadowEnabled']}；"
                         f"smoothing：{layer['smoothing']}；offset：{layer['offset']}")
            if layer["texture"]:
                lines.append(f"- 贴图（texture）：`{layer['texture']}`")
            for field, node in layer["colors"].items():
                lines.append("")
                lines.append(f"**{field}**：scale = {node['scale']}，angle = {node['angle']}，"
                             f"percent1_2 = {node['percent1_2']}，percent2_3 = {node['percent2_3']}，"
                             f"linear = {node['linear']}")
                lines.append("")
                lines.append("| 槽 | 存的颜色 | change | HSB 偏移 | percent | 实际颜色 |")
                lines.append("| --- | --- | --- | --- | --- | --- |")
                for slot, item in node["slots"].items():
                    actual = item.get("actual")
                    actual_text = f"`{actual['hex']}`" if actual else "—"
                    lines.append(f"| {slot} | {item['stored']} | {item['change']} | "
                                 f"{item['hsbOffset']} | {item['percent']} | {actual_text} |")
            lines.append("")
        lines.append("### 贴图素材")
        lines.append("")
        lines.append("| 文件 | 大小(字节) | 尺寸 | RGB 均值 | alpha 均值 | 提取出的 PNG |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for asset in style["assets"]:
            lines.append(f"| `{asset['file']}` | {asset.get('bytes')} | {asset.get('shape')} | "
                         f"{asset.get('rgb_mean')} | {asset.get('alpha_mean')} | {asset.get('extracted', '—')} |")
        lines.append("")
    lines += [
        "## 2. 已经验出来的规则",
        "",
        "1. **换色**：`change: true` → 文字色 + HSB 偏移；`change: false` → 用 `color` 存的值。",
        "   第一套花字用草稿封面（剪映自己渲的 t=0 帧）验过：白描边 + 深红渐变光泽的观感能对上。",
        "2. **绘制顺序**：按 `scale` 从大到小画（外扩大的在下面），同 scale 按数组顺序。",
        "   蓝底那套（数组顺序正好是白/黑/红/蓝，scale 递增）反过来画 = 同一条规则；",
        "   第一套按这条规则画（L3 白描边、L4 白底 → L1 平红 → L2 渐变光泽在最上）和封面最像。",
        "3. **贴图**：`.texture` 是引擎私有容器，里面内嵌 PNG（已提取）；合成时要按**直通 alpha** 算",
        "   （透明区的 RGB 是噪声，直接混会出彩色麻点，踩过）。",
        "4. **渐变方向**：引擎的 UV 是 **Y 轴朝上**，我们图的 v 朝下，所以算渐变位置时 v 要取负；",
        "   不翻符号渐变会上下颠倒（拿第一套的封面帧比对出来的）。",
        "5. **渐变按字归一化，贴图按整行**：引擎的 `grad_u/v` 来自每个字的四边形，",
        "   按整行算会把渐变拉成一长条；但贴图（裂纹/光泽）在参考帧里是横跨整行的长纹，",
        "   逐字采样会变成每个字重复一小块（改坏过一次，第一版反而是对的）。",
        "6. **渐变在字形框里只占一段**：引擎的字形四边形比墨迹高、上留白更多，所以",
        "   墨迹的 v 区间是 `[gradient_offset, gradient_offset+gradient_span]`；这两个数是拿参考帧的",
        "   '颜色随高度变化'拟合的（橙黄顶部偏红就是没做这一步）。",
        "7. **带内阴影的层，`offset` 不是几何位移**：它是内阴影的采样偏移（`_ShadowScale`）；",
        "   蓝底那几层没有内阴影，所以这个区别是做完新花字才发现的（位移写错会让字形整体偏 + 变粗）。",
        "",
        "## 3. 还没定/要标定的东西",
        "",
        "1. **贴图采样空间**：贴图用整行坐标 + `texture_scale/texture_strength` 逼近，",
        "   引擎还乘了每字的随机缩放/偏移（`texcoord3/4`），这一块只能近似",
        "   （`texcoord3/4`），我们只能用 `texture_scale/texture_rotate` 按基准帧逼近；",
        "   参数用 `scripts/huazi/tune_new_styles.py <样式> --write` 网格搜索。",
        "2. **渐变的两个中间色槽**：引擎有 `_Color1_2/_Color2_3`，prefab 没存，先用相邻色中点近似。",
        "3. **内阴影的像素换算**：`_ShadowScale` 的 UV 偏移量现在按图层 offset 折算，还没精确对过。",
        "4. **单位换算**：SDF 阈值/位移的比例沿用蓝底标定值（1 SDF 单位 = 字号 × 1.006、",
        "   1 offset 单位 = 字号 × 1.021），再按基准帧乘标定系数（见 `build_style_config.py` 的 CALIBRATION）。",
        "",
        "## 4. 参考帧与验收（验收基准）",
        "",
        "参考帧：用户从剪映导出 `D:\\测试\\新花字1/2/3.mp4`（1920×1080 / 30fps），",
        "已抽帧成 `workspace/reports/huazi/exports/new/<样式 id>.png`（第一套黑底、后两套白底）。",
        "验收脚本：`scripts/huazi/verify_new_styles.py`（逐字对齐 + 结构层 IoU + 边界区 MAE）。",
        "",
        "最终结果（1 像素容差 IoU；结构层定义见脚本 `structure_layers`）：",
        "",
        "| 花字 | 黑描边/阴影 | 白边 | 填充 | 边界区 MAE |",
        "| --- | --- | --- | --- | --- |",
        "| 土酷红色立体渐变 | —（该套无黑层） | **0.9538 过** | **0.9616 过** | 12.7 |",
        "| 橙黄渐变裂纹 | **0.9541 过** | **0.9627 过** | **0.9819 过** | 11.2 |",
        "| 综艺-裂缝 | **0.9661 过** | 0.8379 | 0.9201 | 8.5 |",
        "",
        "另有辅助指标「贴图高光覆盖率」（斜向光泽/裂纹亮区）0.27 / 0.59 / 0.27——",
        "它不是剪映的一层，是填充层上的贴图细节；引擎按每字四边形 + 每字随机缩放采样，",
        "我们只能按字形框 + `texture_scale/texture_strength` 逼近，所以只作参考。",
        "",
        "## 5. 接进应用的状态",
        "",
        "- 三套已写进 `config/huazi_styles.json`（id：`red3d` / `orange_crack` / `crack`），",
        "  由 `scripts/huazi/build_style_config.py --write` 从效果包生成；",
        "- 渲染器 `infra/render/huazi_stages.py` 支持渐变（1~3 色标）、1~3 条描边、贴图、内阴影、模糊；",
        "- 贴图复制到 `workspace/assets/jianying_textures/huazi/`（剪映素材不进 git，换机器要重跑脚本）；",
        "- 逐层 IoU 验收：第一套已开始（对封面），另两套待用户导出参考帧。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    styles = []
    for key, (resource_id, name, sub) in PACKS.items():
        target = WORK / key
        target.mkdir(parents=True, exist_ok=True)
        print("处理", key, resource_id)
        styles.append(style_section(key, resource_id, name, sub, target))
        # 顺手把 prefab/main.scene 的完整 JSON 放到 work 目录，方便逐项核对
        pack = CACHE / resource_id / sub
        for source, out_name in (("effect.prefab", "effect_prefab.json"),
                                 ("main.scene", "main_scene.json")):
            if (pack / source).is_file():
                (target / out_name).write_text(
                    json.dumps({"records": container_json(pack / source)},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text(md_for(styles), encoding="utf-8")
    print("写出", OUT_MD, OUT_MD.stat().st_size, "字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
