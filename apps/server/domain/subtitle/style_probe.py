"""把逐行量测样本合成工程主样式 + 每行完整覆盖。

用户口径（2026-11-04 更新）：
  · 一段口播里字号/位置/字距/描边统一，逐行只保留颜色差异；
  · 量到纯色的行越多越准；花字/量不到的行落回主样式兜底；
  · 主样式 = 屏幕上停留最久的纯色组（字幕行总时长 → 行数 → 亮度）。
"""

from dataclasses import dataclass, field, fields, replace

import numpy as np

from .fonts import DEFAULT_FONT, font_fields
from .style_spec import SubtitleStyleSpec

DEFAULT_OUTLINE_PCT = 0.4297
@dataclass(frozen=True)
class ProbeOptions:
    """判断阈值。配置里给了就覆盖；不认识的字段忽略。"""

    min_pure_samples: int = 2
    min_confidence: float = 0.55
    #: 低置信度保护：纯色行之间颜色/字号不统一（mixed）且置信度低于这个值，就整份不写样式。
    #: 宁可用已有/默认样式，也别把「紫色字幕 + 偏左位置」这种量错的结果写进工程。
    mixed_min_confidence: float = 0.70
    #: 字体识别置信度低于这个值就不回填字体（宁可默认字体，也别把错字体写死进工程）。
    min_font_confidence: float = 0.50
    font: str = DEFAULT_FONT
    outline_pct: float = DEFAULT_OUTLINE_PCT
    #: 两个颜色差多少以内算同一种（压缩会让同一行的字色漂 1~3 个色阶）
    color_merge_distance: float = 40.0
    #: 行内量到的位置跟全片主位置差太远时，按主位置落（多半是量到半行/背景）
    position_snap: float = 0.05
    #: 量出来的水平中心离画布中心多近就按中心落（字幕通常居中排）
    center_tolerance: float = 0.06
    #: 同一行由多段 caption 合并来、字号量出两个值时，按这个相对差聚成一类再投票
    size_cluster_ratio: float = 0.10

    @classmethod
    def from_dict(cls, data: dict | None) -> "ProbeOptions":
        known = {item.name for item in fields(cls)}
        picked = {key: value for key, value in (data or {}).items() if key in known}
        return replace(cls(), **picked)

@dataclass(frozen=True)
class ProbeResult:
    """量测结论：主样式（None=不用）、逐行覆盖、来源说明、给人看的提醒。"""

    style: dict | None = None
    line_styles: dict[str, dict] = field(default_factory=dict)
    source: dict | None = None
    warnings: tuple[str, ...] = ()
    font: str | None = None
    font_confidence: float | None = None
    font_warning: str = ""
def probe_style(measurement: dict | None, lines: list[dict],
                options: ProbeOptions | dict | None = None) -> ProbeResult:
    """量测结果 + 待烧的字幕行 → 工程主样式和每行的完整覆盖。"""
    settings = options if isinstance(options, ProbeOptions) else ProbeOptions.from_dict(options)
    measurement = measurement or {}
    samples = list(measurement.get("samples") or [])
    pure = [item for item in samples if item.get("pure")]
    font = _trustworthy_font(font_fields(measurement), settings)
    if len(pure) < settings.min_pure_samples:
        return _no_style(pure, measurement, font)
    confidence = float(measurement.get("confidence") or 0.0)
    if confidence < settings.min_confidence:
        return _low_confidence(confidence, False, font)
    mixed = _mixed_styles(pure, settings)
    if mixed and confidence < settings.mixed_min_confidence:
        return _low_confidence(confidence, True, font)
    center = _center_of(measurement, settings.center_tolerance)
    rows = _line_rows(pure, lines, settings, center)
    if not rows:
        return ProbeResult(warnings=("没把量到的字幕行对上，这次先用全局配置",), **font)
    style = _style_of(_main_row(rows, settings), measurement, settings)
    if style is None:
        return ProbeResult(warnings=("量出来的字幕样式超出可用范围，这次先用全局配置",), **font)
    line_styles = {line_id: _full_patch(row, style)
                   for line_id, row in rows.items()}
    warnings = [f"原片有 {len(line_styles)} 行字幕按行对齐了字号/颜色/位置"]
    if measurement.get("font_warning"):
        warnings.append(str(measurement["font_warning"]))
    skipped = len(samples) - len(pure)
    if skipped:
        warnings.append(f"有 {skipped} 行字幕像花字或没量准，没有单独对齐")
    source = {"kind": "measured", "sample": str(pure[0].get("text") or "")[:20],
              "confidence": round(confidence, 2), "mixed": mixed,
              "font": str(measurement.get("font") or settings.font)}
    if measurement.get("font_confidence") is not None:
        source["font_confidence"] = round(float(measurement["font_confidence"]), 2)
    return ProbeResult(style=style, line_styles=line_styles, source=source,
                       warnings=tuple(warnings), **font)


def _no_style(pure: list, measurement, font: dict) -> ProbeResult:
    if pure:
        reason = f"只量到 {len(pure)} 行纯色字幕，不够判断全片样式"
    elif measurement.get("samples"):
        reason = "原片字幕像花字或颜色不统一"
    else:
        reason = "原片字幕像花字或颜色不统一" if measurement.get("skipped") else "没量到原片字幕样式"
    warnings = (f"{reason}，这次先用全局配置",)
    if font.get("font_warning"):
        warnings += (str(font["font_warning"]),)
    return ProbeResult(warnings=warnings, **font)


def _trustworthy_font(font: dict, settings: ProbeOptions) -> dict:
    """字体识别置信度不够就不回填 —— 宁可用默认字体，也别把错字体写死进工程。

    `font_confidence` 缺失（老量测结果）保持旧行为：照样回填。
    """
    confidence = font.get("font_confidence")
    if not font.get("font") or confidence is None:
        return font
    if float(confidence) < settings.min_font_confidence:
        return {**font, "font": None}
    return font


def _mixed_styles(pure: list[dict], settings: ProbeOptions) -> bool:
    """纯色行之间颜色/字号明显不统一：原片混了多种字幕样式，或把花字/背景量进来了。

    只看**纯色行**（非纯色行本来就不参与对齐）。颜色按 `color_merge_distance`
    聚类，字号按 `size_cluster_ratio` 判差；任一维度不统一就算 mixed。
    """
    colors: list[str] = []
    sizes: list[float] = []
    for item in pure:
        color = str(item.get("color") or "").strip().upper()
        if color and all(_distance(color, known) > settings.color_merge_distance
                         for known in colors):
            colors.append(color)
        size = item.get("size_pct")
        if isinstance(size, (int, float)) and not isinstance(size, bool):
            sizes.append(float(size))
    if len(colors) > 1:
        return True
    if len(sizes) >= 2:
        small, largest = min(sizes), max(sizes)
        return largest - small > settings.size_cluster_ratio * max(small, 1e-6)
    return False


def _low_confidence(confidence: float, mixed: bool, font: dict) -> ProbeResult:
    """置信度不够：不写样式、不写逐行覆盖；只保留可信的字体结论。"""
    why = f"置信度 {confidence:.2f}" + ("，颜色/字号不统一" if mixed else "")
    return ProbeResult(
        warnings=(f"原片字幕样式量得不准（{why}），这次沿用原来的样式",), **font)

# ---------- 样本 → 字幕行 ----------

def _center_of(measurement: dict, tolerance: float = 0.06) -> tuple[float, float]:
    """全片字幕的大致中心（x, y），逐行位置离它太远就往回吸。

    水平方向离画布中心很近时归中：原片量测的包围盒偶尔会漏掉左侧字形，
    中心会偏右几个百分点，字幕本身其实是居中排的。
    """
    main = measurement.get("main") or {}
    x = float(main.get("position_x") or 0.5)
    if abs(x - 0.5) <= tolerance:
        x = 0.5
    return (x, float(main.get("position_y") or 0.72))


def _line_rows(pure: list[dict], lines: list[dict], settings,
               center: tuple[float, float]) -> dict[str, dict]:
    """每条字幕行一个代表样式；同一行被多段 caption 覆盖时按多数派合并。"""
    rows: dict[str, dict] = {}
    for line in lines:
        matched = _matched_samples(line, pure)
        if not matched:
            continue
        groups = _color_groups(matched, settings)
        chosen = max(groups, key=lambda group: (len(group), _mean_luminance(group)))
        row = _representative(chosen, settings)
        _snap_position(row, center, settings.position_snap,
                       settings.center_tolerance)
        row["duration"] = max(int(line.get("end_frame", 0))
                              - int(line.get("start_frame", 0)), 0)
        rows[str(line.get("id"))] = row
    return rows


def _matched_samples(line: dict, pure: list[dict]) -> list[dict]:
    start = int(line.get("start_frame", 0))
    end = int(line.get("end_frame", 0))
    overlapping = [item for item in pure
                   if int(item.get("start_frame", 0)) < end
                   and start < int(item.get("end_frame", 0))]
    if overlapping:
        return overlapping
    text = str(line.get("text") or "")
    return [item for item in pure if str(item.get("text") or "") == text]


def _color_groups(samples: list[dict], settings) -> list[list[dict]]:
    """按填充色聚类（描边常缺测/偏色，不参与聚类，整组定下来后取多数派）。"""
    groups: list[list[dict]] = []
    colors: list[str] = []
    for item in samples:
        color = str(item.get("color") or "#FFFFFF")
        for index, anchor in enumerate(colors):
            if _distance(color, anchor) <= settings.color_merge_distance:
                groups[index].append(item)
                break
        else:
            colors.append(color)
            groups.append([item])
    return groups


def _representative(group: list[dict], settings: "ProbeOptions | None" = None) -> dict:
    """一整行字幕的代表样式：字号按多数票、几何取中位数、颜色取均值。"""
    ratio = settings.size_cluster_ratio if settings else 0.10
    chosen = _size_cluster(group, ratio)
    return {"color": _mean_hex(group, "color"),
            "outline_color": _mode_hex(group, "outline_color"),
            "size_pct": _median([item["size_pct"] for item in chosen]),
            "position_x": _median([item["position_x"] for item in group]),
            "position_y": _median([item["position_y"] for item in group]),
            "width_scale": _median([item["width_scale"] for item in chosen]),
            "letter_spacing_pct": _median([item["letter_spacing_pct"]
                                           for item in chosen])}


def _size_cluster(group: list[dict], ratio: float) -> list[dict]:
    """同一行由多段 caption 合并、字号量出两个值时：取出现最多的那类，
    平票取小的（放大容易出框）；字宽/字距跟着这一簇走。"""
    clusters: list[list[dict]] = []
    for item in group:
        size = float(item["size_pct"])
        for cluster in clusters:
            if abs(size - cluster[0]["size_pct"]) <= max(cluster[0]["size_pct"] * ratio,
                                                         1e-6):
                cluster.append(item)
                break
        else:
            clusters.append([item])
    return max(clusters, key=lambda cluster: (len(cluster), -cluster[0]["size_pct"]))


def _snap_position(row: dict, center: tuple[float, float], limit: float,
                   center_tolerance: float = 0.06) -> None:
    """量到半行/背景时位置会偏；离中心太远按中心落，靠近中心则直接归中。

    字幕通常居中排；量测包围盒漏掉左/右侧字形时中心会偏几个百分点，
    这种小偏差也要归中，否则预览/出片看起来整排字幕往一边歪。
    """
    for key, anchor in (("position_x", center[0]), ("position_y", center[1])):
        value = float(row[key])
        if key == "position_x" and abs(value - 0.5) <= center_tolerance:
            row[key] = 0.5
        elif abs(value - anchor) > limit:
            row[key] = anchor


def _main_row(rows: dict[str, dict], settings) -> dict:
    """主样式 = 屏幕上停留时间最长的纯色组（其次行数、再次亮色）。"""
    groups: dict[tuple, list[dict]] = {}
    for row in rows.values():
        groups.setdefault(_group_key(row, list(groups), settings), []).append(row)
    best = max(groups.values(), key=lambda group: (
        sum(row.get("duration", 0) for row in group), len(group),
        _mean_luminance(group)))
    return _representative(best, settings)


def _group_key(row: dict, existing: list, settings) -> tuple:
    color = str(row.get("color") or "#FFFFFF")
    for key in existing:
        if _distance(color, key[0]) <= settings.color_merge_distance:
            return key
    return (color,)


def _style_of(main: dict, measurement: dict, settings) -> dict | None:
    outline = main.get("outline_color")
    outline_pct = settings.outline_pct
    if outline and measurement.get("outline_pct"):
        outline_pct = float(measurement["outline_pct"])
    geometry = {
        "font": str(measurement.get("font") or settings.font),
        "size_pct": float(main.get("size_pct") or 4.5),
        "position_x": float(main.get("position_x") or 0.5),
        "position_y": float(main.get("position_y") or 0.72),
        "color": str(main.get("color") or "#FFFFFF"),
        "outline_color": outline or "#000000",
        "outline_pct": outline_pct if outline else 0.0,
        "width_scale": 1.0,
        "letter_spacing_pct": 0.0,
        "line_spacing_pct": 0.0,
    }
    payload = {**SubtitleStyleSpec().to_dict(), **geometry}
    payload["size_pct"] = _clamp(payload["size_pct"], 0.5, 20.0)
    payload["position_x"] = _clamp(payload["position_x"], 0.0, 1.0)
    payload["position_y"] = _clamp(payload["position_y"], 0.0, 1.0)
    payload["width_scale"] = 1.0
    payload["letter_spacing_pct"] = _clamp(payload["letter_spacing_pct"], -20.0, 50.0)
    try:
        return SubtitleStyleSpec.from_dict(payload).to_dict()
    except ValueError:
        return None


def _full_patch(row: dict, style: dict) -> dict:
    """所有行共用同一套字号/位置/字距；逐行只保留颜色差异（重点字换色）。

    用户口径：一段口播里字体、字号、字距、位置都一样，不能因为背景干扰
    把某一行放大/拉宽/挪位置。颜色可以逐行不同（原片的重点字变色）。
    """
    return {
        "size_pct": round(float(style["size_pct"]), 2),
        "color": str(row["color"]),
        "outline_color": str(row.get("outline_color") or style["outline_color"]),
        "position_x": round(float(style["position_x"]), 4),
        "position_y": round(float(style["position_y"]), 4),
        "width_scale": 1.0,
        "letter_spacing_pct": 0.0,
    }


# ---------- 小工具 ----------

def _mean_hex(rows: list[dict], key: str) -> str:
    values = [_rgb(item[key]) for item in rows if item.get(key)]
    if not values: return "" if key == "outline_color" else "#FFFFFF"
    mean = np.asarray(values, dtype=np.float32).mean(axis=0)
    return "#%02X%02X%02X" % tuple(int(round(value)) for value in mean)


def _mode_hex(rows: list[dict], key: str) -> str | None:
    """整组字幕的描边色取出现最多的那种；一个都没有就 None（无描边）。"""
    values = [str(item[key]) for item in rows if item.get(key)]
    return None if not values else max(set(values), key=values.count)


def _mean_luminance(rows: list[dict]) -> float:
    values = [_luminance(str(row.get("color") or "#FFFFFF")) for row in rows]
    return float(np.mean(values)) if values else 0.0


def _luminance(color: str) -> float:
    red, green, blue = _rgb(color)
    return (0.299 * red + 0.587 * green + 0.114 * blue) / 255.0


def _distance(first: str, second: str) -> float:
    if not first or not second:
        return 0.0 if first == second else 999.0
    one = np.asarray(_rgb(first), dtype=np.float32)
    two = np.asarray(_rgb(second), dtype=np.float32)
    return float(np.sqrt(((one - two) ** 2).sum()))


def _rgb(color: str) -> tuple[int, int, int]:
    text = str(color or "").lstrip("#")
    if len(text) != 6:
        return (255, 255, 255)
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def _median(values: list[float]) -> float:
    return float(np.median(values)) if values else 0.0


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(float(value), low), high)
