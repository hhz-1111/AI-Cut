"""读整行特效参数表（`config/text_effects.json`）并求值 AE 曲线。

这张表由 `scripts/anim/build_effect_config.py` 从剪映效果包生成（参数不手抄），
产品运行时不依赖剪映包。这里只做两件事：把表读成对象、把曲线算成数值。

曲线求值严格照 `AETools.GetVal`：段内 `remap01(start,end,frame)` → 三次贝塞尔
反解 x 得到 y → 线性混 from/to；段外取首/末值。二分容差和迭代上限也和 Lua 一样。
"""

import json
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from ..project.cache_fs import cache_key


@dataclass(frozen=True)
class CurveSegment:
    """一条曲线里的一个关键段（帧区间左闭右开，和 Lua 一致）。"""

    start: float
    end: float
    bezier: tuple[float, float, float, float]
    value_from: float
    value_to: float


@dataclass(frozen=True)
class Curve:
    """一条 AE 曲线：0..all_frame 帧的时间轴 + 若干段。"""

    all_frame: float
    segments: tuple[CurveSegment, ...]

    def value(self, frame: float) -> float:
        for segment in self.segments:
            if segment.start <= frame < segment.end:
                progress = _remap01(segment.start, segment.end, frame)
                eased = _bezier_y(segment.bezier, progress)
                return segment.value_from + (segment.value_to - segment.value_from) * eased
        first = self.segments[0]
        if frame < first.start:
            return first.value_from
        return self.segments[-1].value_to


def _remap01(a: float, b: float, x: float) -> float:
    if x < a:
        return 0.0
    if x > b:
        return 1.0
    return (x - a) / (b - a)


def _bezier_y(bezier, x: float) -> float:
    """三分量三次贝塞尔：P0=(0,0) P1=bezier[0:2] P2=bezier[2:4] P3=(1,1)。

    反解 x 用二分（Lua 的 `_getBezier01X`：`te-ts<0.001` 且最多 50 次）。
    """
    x1, y1, x2, y2 = [float(value) for value in bezier]
    low, high = 0.0, 1.0
    for _ in range(50):
        middle = (low + high) / 2.0
        if _bezier_point(0.0, x1, x2, 1.0, middle) > x:
            high = middle
        else:
            low = middle
        if high - low < 0.001:
            break
    return _bezier_point(0.0, y1, y2, 1.0, (low + high) / 2.0)


def _bezier_point(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
    inv = 1.0 - t
    return (p0 * inv * inv * inv + 3 * p1 * inv * inv * t
            + 3 * p2 * inv * t * t + p3 * t * t * t)


@dataclass(frozen=True)
class SequenceRef:
    """一组序列帧（WorldsMask / LZ）。素材目录不在仓库里，运行时按名字找。"""

    name: str
    pattern: str
    frames: int
    last_index: int
    premultiplied: bool = False


@dataclass(frozen=True)
class EffectPreset:
    """一套整行特效的全部参数（原始字典给渲染器用，曲线/序列另外解析）。"""

    id: str
    name: str
    package_id: str
    duration_sec: Fraction
    max_sec: Fraction | None
    sequences: dict[str, SequenceRef] = field(default_factory=dict)
    curves: dict[str, Curve] = field(default_factory=dict)
    params: dict = field(default_factory=dict)

    def digest(self) -> str:
        """参数指纹，进烘焙缓存键（改一个数就重烘）。"""
        raw = json.dumps(self.params, ensure_ascii=False, sort_keys=True)
        return cache_key(raw, digest_len=12)


@dataclass(frozen=True)
class EffectCatalog:
    """整张特效表。空表 = 这台机器/这次部署不做整行特效（退回老链路）。"""

    presets: dict[str, EffectPreset] = field(default_factory=dict)
    source: str = ""

    @property
    def is_empty(self) -> bool:
        return not self.presets

    def get(self, effect_id: str) -> EffectPreset:
        preset = self.presets.get(str(effect_id))
        if preset is None:
            names = "、".join(sorted(self.presets)) or "（空）"
            raise ValueError(f"不认识的整行特效「{effect_id}」。可用的有：{names}")
        return preset

    def ids(self) -> list[str]:
        return sorted(self.presets)


def load_effect_catalog(path) -> EffectCatalog:
    """读参数表。文件不存在 = 空表（当没配，不报错）；写坏了 = 中文报错。"""
    if path is None:
        return EffectCatalog()
    target = Path(path)
    if not target.is_file():
        return EffectCatalog(source=str(target))
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"整行特效参数表读不出来（{target}）：{exc}") from exc
    effects = data.get("effects") if isinstance(data, dict) else None
    if not isinstance(effects, dict):
        raise ValueError(f"整行特效参数表里 effects 要是一个对象（{target}）")
    presets = {key: _preset_of(key, value, target) for key, value in effects.items()}
    return EffectCatalog(presets=presets, source=str(target))


def _preset_of(effect_id: str, raw, target: Path) -> EffectPreset:
    where = f"特效「{effect_id}」"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} 要是一个对象（{target}）")
    curves = _curves_of(raw.get("curves"), where)
    return EffectPreset(
        id=effect_id,
        name=str(raw.get("name") or effect_id),
        package_id=str(raw.get("package_id") or ""),
        duration_sec=_sec_of(raw.get("duration_sec"), where, "duration_sec"),
        max_sec=_optional_sec(raw.get("max_sec"), where, "max_sec"),
        sequences=_sequences_of(raw.get("sequences"), where),
        curves=curves,
        params=raw,
    )


def _sequences_of(raw, where: str) -> dict[str, SequenceRef]:
    if not isinstance(raw, dict):
        return {}
    return {key: SequenceRef(name=str(item["name"]),
                             pattern=str(item.get("pattern") or "LZ_%05d.png"),
                             frames=int(item.get("frames") or 1),
                             last_index=int(item.get("last_index") or 0),
                             premultiplied=bool(item.get("premultiplied")))
            for key, item in raw.items()}


def _curves_of(raw, where: str) -> dict[str, Curve]:
    if not isinstance(raw, dict):
        return {}
    curves = {}
    for name, item in raw.items():
        all_frame = float(item.get("all_frame") or 0)
        segments = tuple(
            CurveSegment(start=float(segment["start"]),
                         end=float(segment["end"]),
                         bezier=tuple(float(value) for value in segment["bezier"]),
                         value_from=_scalar(segment["values"][0]),
                         value_to=_scalar(segment["values"][1]))
            for segment in item.get("segments") or [])
        if all_frame > 0 and segments:
            curves[str(name)] = Curve(all_frame=all_frame, segments=segments)
    if not curves:
        raise ValueError(f"{where} 里一条曲线都没有（curves 写坏了？）")
    return curves


def _scalar(value) -> float:
    if isinstance(value, (list, tuple)):
        return float(value[0])
    return float(value)


def curve_value(curve: Curve | dict, frame: float) -> float:
    """兼容两种用法：`Curve` 对象或原始配置字典。"""
    if isinstance(curve, Curve):
        return curve.value(frame)
    parsed = _curve_from_raw(curve)
    return parsed.value(frame)


def _curve_from_raw(raw: dict) -> Curve:
    segments = tuple(
        CurveSegment(start=float(segment["start"]), end=float(segment["end"]),
                     bezier=tuple(float(value) for value in segment["bezier"]),
                     value_from=_scalar(segment["values"][0]),
                     value_to=_scalar(segment["values"][1]))
        for segment in raw.get("segments") or [])
    return Curve(all_frame=float(raw.get("all_frame") or 0), segments=segments)


def _sec_of(raw, where: str, field_name: str) -> Fraction:
    try:
        return Fraction(str(raw))
    except (ValueError, TypeError, ZeroDivisionError) as exc:
        raise ValueError(f"{where} 的 {field_name} 要是秒数，收到 {raw!r}") from exc


def _optional_sec(raw, where: str, field_name: str) -> Fraction | None:
    if raw in (None, ""):
        return None
    return _sec_of(raw, where, field_name)
