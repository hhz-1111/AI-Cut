"""检测结果落盘：`DetectionResult` ↔ JSON，外加一个 schema 版本号。

**为什么要有它**：检测结果以前只在进程内存里（`api/detection_cache.py`），
服务一重启就得重新切镜头、重查一遍分类缓存。逐镜头分类的结果虽然已经落盘
（`shot_classifications.json`），但整份结果（镜头边界、建议区间）还得再算。
把整份结果存下来，重启后直接复用。

**帧号是唯一真相**：total_frames / replaceable / shots 存的全是帧号；另外存一份
检测时的 fps —— 缓存 key 里没有 fps，靠它发现"同一条片子换了帧率"。

**schema 变了就升 SCHEMA_VERSION**：旧 JSON 宁可当未命中，也不能把缺字段的
半份结果塞回去 —— 那会让界面和配镜拿着不完整的数据跑。
"""

from ...domain.video import BrollInterval, DetectionResult, Shot

#: 落盘结构版本。字段/含义一变就 +1：旧缓存一律当未命中。
#: v3（2026-11-14）：判类改成结构化证据 + 边界复核，旧结果的区间不再可信。
SCHEMA_VERSION = "3"

#: 落盘 fps 和读回 fps 的容差。JSON 的 float 能原样往返，给一点余量防止
#: Fraction 转 float 的实现差异；超了说明帧号的含义变了，缓存不能用。
_FPS_TOLERANCE = 0.01


def to_dict(result: DetectionResult, fps: float) -> dict:
    """整份检测结果 → JSON 字典。"""
    data = result.to_dict()
    data["fps"] = float(fps)
    data["shots"] = [_shot_dict(shot) for shot in result.shots]
    data["kinds"] = list(result.kinds)
    data["scenes"] = list(result.scenes)
    data["warnings"] = list(result.warnings)
    return data


def from_dict(data: dict | None, fps: float) -> DetectionResult | None:
    """JSON 字典 → DetectionResult；字段缺失/类型不对返回 None（上层当未命中）。"""
    if not isinstance(data, dict):
        return None
    total = _int_of(data.get("total_frames"))
    shots = _shots_of(data.get("shots"))
    intervals = _intervals_of(data.get("replaceable"), total)
    kinds = _strings_of(data.get("kinds"))
    scenes = _strings_of(data.get("scenes"))
    warnings = _strings_of(data.get("warnings"))
    total_shots = _int_of(data.get("total_shots"))
    talking_shots = _int_of(data.get("talking_shots"))
    if any(part is None for part in
           (total, shots, intervals, kinds, scenes, warnings, total_shots, talking_shots)):
        return None
    if not len(shots) == len(kinds) == len(scenes):
        return None
    if not _fps_matches(data.get("fps"), fps):
        return None
    return DetectionResult(
        total_frames=total,
        total_shots=total_shots,
        talking_shots=talking_shots,
        replaceable=intervals,
        shots=tuple(shots),
        kinds=tuple(kinds),
        scenes=tuple(scenes),
        warnings=tuple(warnings),
    )


def _intervals_of(raw, total: int | None) -> list[BrollInterval] | None:
    """读建议区间；区间必须完整落在 [0, total) 里，否则这份缓存不能信。"""
    if not isinstance(raw, list) or total is None:
        return None
    intervals = [_interval_of(item) for item in raw]
    if any(item is None for item in intervals):
        return None
    if any(item.start_frame >= item.end_frame or item.end_frame > total
           for item in intervals):
        return None
    return intervals


def _interval_of(raw) -> BrollInterval | None:
    if not isinstance(raw, dict):
        return None
    start = _int_of(raw.get("start_frame"))
    end = _int_of(raw.get("end_frame"))
    confidence = _number_of(raw.get("confidence"))
    shots = _int_of(raw.get("shots"))
    reasons = _strings_of(raw.get("reasons"))
    if any(part is None for part in (start, end, confidence, shots, reasons)):
        return None
    return BrollInterval(start_frame=start, end_frame=end, confidence=confidence,
                         shots=shots, reasons=reasons)


def _shots_of(raw) -> list[Shot] | None:
    if not isinstance(raw, list):
        return None
    shots: list[Shot] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        start = _int_of(item.get("start_frame"))
        end = _int_of(item.get("end_frame"))
        if start is None or end is None or start >= end:
            return None
        shots.append(Shot(start_frame=start, end_frame=end))
    return shots


def _fps_matches(raw, fps: float) -> bool:
    """存下来的 fps 跟这次读的 fps 对不上 → 这份缓存的帧号含义变了。

    缓存 key 里有源片路径/大小/帧数，**没有 fps**。同一条片子换了帧率（或工程
    帧率被改过）时，只能靠存下来的 fps 发现。
    """
    if raw is None or fps <= 0:
        return True
    value = _number_of(raw)
    if value is None:
        return True
    return abs(value - float(fps)) <= _FPS_TOLERANCE


def _shot_dict(shot: Shot) -> dict:
    return {"start_frame": shot.start_frame, "end_frame": shot.end_frame}


def _int_of(value) -> int | None:
    """JSON 整数。bool 是 int 的子类，要排掉（True 会被当成 1）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _number_of(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _strings_of(value) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return list(value)
