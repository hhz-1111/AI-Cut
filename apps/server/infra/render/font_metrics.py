"""从字体文件里读每个字的真实宽度（advance）。

为什么不用估：花字要精确落在"选中的那几个字"上，中英文混排时按固定系数估
会偏 1~2 像素甚至更多。这里直接读 TrueType/OpenType 的 `cmap + hmtx`，
只算 advance（和 upem 的比值），和字号无关。

不引入 fontTools：项目不想多一个依赖，这里只解析需要的几张表（cmap/hmtx/head/hhea/maxp）。
"""

from functools import lru_cache
from pathlib import Path
import struct


class FontMetricError(ValueError):
    """字体文件读不出宽度。消息给人看。"""


def advance_em(font_file: Path, text: str) -> float:
    """一段文字的总 advance（单位：em，和字号无关）。读不出来返回 0。"""
    try:
        metrics = _metrics_of(Path(font_file))
    except (OSError, FontMetricError, struct.error, IndexError):
        return 0.0
    return sum(metrics.advance_of(char) for char in text) / metrics.upem


class _Metrics:
    def __init__(self, upem: int, advances: dict[int, int], lookup) -> None:
        self.upem = upem
        self._advances = advances
        self._lookup = lookup

    def advance_of(self, char: str) -> float:
        gid = self._lookup(ord(char))
        return self._advances.get(gid, self._advances.get(0, 0))


@lru_cache(maxsize=16)
def _metrics_of(font_file: Path) -> _Metrics:
    data = font_file.read_bytes()
    tables = _tables(data)
    upem = struct.unpack_from(">H", data, tables["head"] + 18)[0] or 1000
    long_metrics = struct.unpack_from(">H", data, tables["hhea"] + 34)[0]
    glyphs = struct.unpack_from(">H", data, tables["maxp"] + 4)[0]
    advances = _advances(data, tables["hmtx"], long_metrics, glyphs)
    lookup = _cmap_lookup(data, tables["cmap"])
    return _Metrics(upem, advances, lookup)


def _tables(data: bytes) -> dict[str, int]:
    count = struct.unpack_from(">H", data, 4)[0]
    tables: dict[str, int] = {}
    for index in range(count):
        record = 12 + index * 16
        tag = data[record:record + 4].decode("latin-1")
        offset = struct.unpack_from(">I", data, record + 8)[0]
        tables[tag] = offset
    return tables


def _advances(data: bytes, offset: int, long_count: int, glyphs: int) -> dict[int, int]:
    rows = max(long_count, 1)
    values: list[int] = []
    for index in range(rows):
        values.append(struct.unpack_from(">H", data, offset + index * 4)[0])
    table = {index: value for index, value in enumerate(values)}
    last = values[-1]
    for gid in range(rows, glyphs):
        table[gid] = last
    return table


def _cmap_lookup(data: bytes, offset: int):
    count = struct.unpack_from(">H", data, offset + 2)[0]
    best = None
    for index in range(count):
        record = offset + 4 + index * 8
        platform, encoding = struct.unpack_from(">HH", data, record)
        sub = offset + struct.unpack_from(">I", data, record + 4)[0]
        score = 2 if (platform, encoding) == (3, 10) else 1
        if best is None or score > best[0]:
            best = (score, sub)
    sub = best[1] if best else offset
    fmt = struct.unpack_from(">H", data, sub)[0]
    if fmt == 12:
        return _format12(data, sub)
    if fmt == 4:
        return _format4(data, sub)
    raise FontMetricError(f"不支持的 cmap 格式：{fmt}")


def _format12(data: bytes, offset: int):
    groups = struct.unpack_from(">I", data, offset + 12)[0]
    ranges = []
    for index in range(groups):
        start, end, gid = struct.unpack_from(">III", data, offset + 16 + index * 12)
        ranges.append((start, end, gid))

    def lookup(code: int) -> int:
        for start, end, gid in ranges:
            if start <= code <= end:
                return gid + code - start
        return 0

    return lookup


def _format4(data: bytes, offset: int):
    seg_x2 = struct.unpack_from(">H", data, offset + 6)[0]
    segments = seg_x2 // 2
    ends = struct.unpack_from(f">{segments}H", data, offset + 14)
    starts_off = offset + 14 + seg_x2 + 2
    starts = struct.unpack_from(f">{segments}H", data, starts_off)
    deltas_off = starts_off + seg_x2
    deltas = struct.unpack_from(f">{segments}h", data, deltas_off)
    ranges_off = deltas_off + seg_x2

    def lookup(code: int) -> int:
        for index in range(segments):
            if not (starts[index] <= code <= ends[index]):
                continue
            delta = deltas[index]
            range_offset = struct.unpack_from(">H", data, ranges_off + index * 2)[0]
            if range_offset == 0:
                return (code + delta) & 0xFFFF
            address = ranges_off + index * 2 + range_offset + 2 * (code - starts[index])
            gid = struct.unpack_from(">H", data, address)[0]
            return 0 if gid == 0 else (gid + delta) & 0xFFFF
        return 0

    return lookup
