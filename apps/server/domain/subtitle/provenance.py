"""字幕行来源（origin/source）与「重建时复用旧 id」的纯函数。

为什么单独放：渲染/可见性不看来源（只看 brolls 并集），但编辑语义需要分清
「这行是生成的、手建的、导入的、数字人整轨的」；重建时还要按「同文同时间锚点」
把旧 id / 动画 / 花字带回来（id 稳定：前端拿 id 当 key 记选中和动画面板）。

只加可选字段：旧工程没有 origin 一律当 unknown；不 bump schema、不写迁移。
"""

ORIGIN_MANUAL = "manual"
ORIGIN_GENERATED = "generated"
ORIGIN_IMPORTED = "imported"
ORIGIN_DIGITAL_HUMAN = "digital_human"
ORIGIN_UNKNOWN = "unknown"
ORIGINS = (ORIGIN_MANUAL, ORIGIN_GENERATED, ORIGIN_IMPORTED,
           ORIGIN_DIGITAL_HUMAN, ORIGIN_UNKNOWN)

#: 重建/重排文字时要跟着旧行走的装饰字段（不涉及文字/时间）。
DECORATION_KEYS = ("animation", "huazi")


def normalize_origin(value) -> str:
    """把 origin 归一：认识的枚举原样返回，其它（含缺失）当 unknown。"""
    text = str(value or "").strip()
    return text if text in ORIGINS else ORIGIN_UNKNOWN


def anchor_of(line: dict) -> tuple[str, int]:
    """「同文同时间锚点」：重建前后文字和起点都没变，就认为是同一行。"""
    return str(line.get("text") or "").strip(), int(line.get("start_frame", 0) or 0)


def stamp(lines: list[dict], origin: str, source: dict | None = None) -> list[dict]:
    """给一批行打上来源标记（生成行统一 generated + 源片文案版本）。"""
    normalized = normalize_origin(origin)
    out: list[dict] = []
    for line in lines:
        row = {**line, "origin": normalized}
        if source:
            row["source"] = dict(source)
        out.append(row)
    return out


def carry_over_lines(lines: list[dict], old_lines: list[dict]) -> list[dict]:
    """重建/重排后：同文同时间的旧行 → 复用旧 id，并带过动画/花字。

    对不上就不猜；旧 id 已经被别的行占用的不覆盖（前端拿 id 当 key，重复会串行）。
    """
    anchors: dict[tuple[str, int], dict] = {}
    for row in old_lines or ():
        key = anchor_of(row)
        if key[0]:
            anchors.setdefault(key, row)
    if not anchors:
        return [dict(row) for row in lines]

    used: set[str] = set()
    out: list[dict] = []
    for line in lines:
        row = dict(line)
        old = anchors.get(anchor_of(row))
        if old is not None:
            extra = {key: old[key] for key in DECORATION_KEYS if old.get(key)}
            old_id = str(old.get("id") or "")
            if old_id and old_id not in used:
                row["id"] = old_id
            row.update(extra)
        used.add(str(row.get("id") or ""))
        out.append(row)
    return out


def outside_lines(lines: list[dict], old_lines: list[dict],
                  ranges: list[tuple[int, int]]) -> list[dict]:
    """把旧行里「完全不在这些区间内」的行补回来，按起点排好。

    重建只重建被空镜盖住的段；区间外的手建/导入行不该被重建吞掉
    （它们留在数据里、由可见性决定不烧，见 domain/render/subtitle_visibility.py）。
    """
    existing = {str(row.get("id") or "") for row in lines}
    extra = [dict(row) for row in old_lines or ()
             if str(row.get("id") or "") not in existing
             and not any(_overlaps(row, start, end) for start, end in ranges)]
    return sorted([*lines, *extra], key=lambda row: int(row.get("start_frame", 0) or 0))


def _overlaps(line: dict, start: int, end: int) -> bool:
    """半开区间 [start, end)：首尾相接不算重叠。"""
    line_start = int(line.get("start_frame", 0) or 0)
    line_end = int(line.get("end_frame", 0) or 0)
    return line_start < end and start < line_end
