"""读动画预设表（`config/text_animations.json`）并逐项校验。

为什么和 `animation_presets.py` 分开：那边是"表长什么样"，这边是"表读不进来
时怎么报错"。报错话术占的地方最多，合在一起会超过 300 行（AGENTS.md §2.2）。

校验原则：**写坏了一个字段就当场说清楚是哪一条、哪条轨道、哪个字段**，
不要默默用默认值 —— 那会让人以为配对了，出片却是另一个样子。
"""

import json
from fractions import Fraction
from pathlib import Path

from .animation_presets import (
    DEFAULT_CLIP_DIRECTION,
    AnimationCatalog,
    AnimationPreset,
    GlowSpec,
    HeadSpec,
    ParticleSpec,
    PerChar,
    TextureRef,
    TrackKey,
)
from .animation_spec import DEFAULT_SEC, AnimationPolicy

#: 认的轨道名。加新轨道要同时改 animation_tags.py。
TRACKS = ("alpha", "scale", "move_x", "move_y", "blur", "clip", "rotate")

#: 擦除方向：从左往右 / 从下往上 / 从右往左 / 从上往下
CLIP_DIRECTIONS = ("ltr", "btt", "rtl", "ttb")

#: 缓动的 y 分量允许的范围（CSS 也允许超出 0~1，用来做回弹）。
EASE_Y_LIMIT = 3.0


def load_catalog(path) -> AnimationCatalog:
    """读预设表。

    `path` 为空 / 文件不存在 = 这次不加动画（空表，不报错，出片不能被配置搞挂）；
    文件写坏了 = 报清楚第几个预设的哪一项不对。
    """
    if path is None:
        return AnimationCatalog()
    target = Path(path)
    if not target.is_file():
        return AnimationCatalog()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"动画预设表读不出来（{target}）：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"动画预设表最外层要是一个对象（{target}）")

    raw_presets = data.get("presets")
    if not isinstance(raw_presets, list):
        raise ValueError(f"动画预设表里的 presets 要是一个数组（{target}）")
    presets = tuple(_preset_of(raw, index) for index, raw in enumerate(raw_presets))
    _check_unique(presets)
    return AnimationCatalog(presets=presets, policy=_policy_of(data.get("policy")))


def _policy_of(raw) -> AnimationPolicy:
    """读时长策略；写错了要说清是哪个字段。"""
    base = AnimationPolicy()
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise ValueError(f"动画预设表的 policy 要是一个对象，收到 {type(raw).__name__}")

    min_sec = _sec_of(raw.get("min_sec"), base.min_sec, "policy.min_sec",
                      allow_zero=True)
    max_sec = _sec_of(raw.get("max_sec"), base.max_sec, "policy.max_sec")
    default_sec = _sec_of(raw.get("default_sec"), base.default_sec, "policy.default_sec")
    hold = _non_negative_int(raw.get("min_hold_frames", base.min_hold_frames),
                             "policy.min_hold_frames")
    if min_sec > max_sec:
        raise ValueError(
            f"policy.min_sec（{float(min_sec)}）不能大于 max_sec（{float(max_sec)}）")
    if not min_sec <= default_sec <= max_sec:
        raise ValueError(
            f"policy.default_sec（{float(default_sec)}）要落在 "
            f"{float(min_sec)}~{float(max_sec)} 之间")
    return AnimationPolicy(min_sec=min_sec, max_sec=max_sec,
                           default_sec=default_sec, min_hold_frames=hold)


def _preset_of(raw, index: int) -> AnimationPreset:
    where = f"第 {index + 1} 个动画预设"
    if not isinstance(raw, dict):
        raise ValueError(f"{where}要是一个对象，收到 {type(raw).__name__}")
    preset_id = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not preset_id or not name:
        raise ValueError(f"{where}缺 id 或 name（两个都要写）")

    direction = str(raw.get("clip_direction") or DEFAULT_CLIP_DIRECTION)
    if direction not in CLIP_DIRECTIONS:
        raise ValueError(
            f"「{name}」的 clip_direction 只能写 {'/'.join(CLIP_DIRECTIONS)}，"
            f"收到 {direction!r}")
    reveal = _flag_of(raw.get("char_reveal"), f"「{name}」的 char_reveal")
    effect = str(raw.get("effect") or "").strip()
    preview_frames = _preview_frames_of(raw.get("preview_frames"), name)
    char_rotate = _number_of(raw.get("char_rotate") or 0.0, f"「{name}」的 char_rotate")
    if not -90.0 <= char_rotate <= 90.0:
        raise ValueError(f"「{name}」的 char_rotate 要在 -90~90 度之间，收到 {char_rotate}")
    texture = _texture_of(raw.get("texture"), name)
    tracks = _tracks_of(raw.get("tracks"), name,
                        allow_empty=reveal or texture is not None)
    if char_rotate and "rotate" not in tracks:
        # 逐字初始倾斜：front 端写 0，`_tag_of` 里再加"随时间回正"的偏移
        tracks["rotate"] = (TrackKey(0.0, 0.0), TrackKey(1.0, 0.0))
    return AnimationPreset(
        id=preset_id,
        name=name,
        jianying=_names_of(raw.get("jianying"), name),
        default_sec=_sec_of(raw.get("default_sec"), DEFAULT_SEC, f"「{name}」的 default_sec"),
        max_sec=_optional_sec_of(raw.get("max_sec"), f"「{name}」的 max_sec"),
        clip_direction=direction,
        per_char=_per_char_of(raw.get("per_char"), name),
        char_reveal=reveal,
        char_rotate=char_rotate,
        glow=_glow_of(raw.get("glow"), name),
        head=_head_of(raw.get("head"), name),
        texture=texture,
        particles=_particles_of(raw.get("particles"), name),
        effect=effect,
        preview_frames=preview_frames,
        tracks=tracks,
    )


def _preview_frames_of(raw, name: str) -> int:
    """动画面板真实预览条的帧数（0 = 没有条图，前端用旧预览）。"""
    if raw is None:
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"「{name}」的 preview_frames 要是整数，收到 {raw!r}") from exc
    if not 0 <= value <= 60:
        raise ValueError(f"「{name}」的 preview_frames 要在 0~60 之间，收到 {value}")
    return value


def _glow_of(raw, name: str) -> GlowSpec | None:
    """文字辉光参数（可选）。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"「{name}」的 glow 要是一个对象")
    color = str(raw.get("color") or "&H0000D7FF&")
    if not (color.startswith("&H") and color.endswith("&")):
        raise ValueError(f"「{name}」glow 的 color 要写成 &HBBGGRR&，收到 {color!r}")
    return GlowSpec(
        color=color,
        blur=_int_of(raw.get("blur"), 0, 40, f"「{name}」glow 的 blur"),
        border=_int_of(raw.get("border"), 0, 20, f"「{name}」glow 的 border"),
    )


def _particles_of(raw, name: str) -> ParticleSpec | None:
    """粒子层参数（可选）。写坏了说清楚是哪个字段不对。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"「{name}」的 particles 要是一个对象")
    count = _int_of(raw.get("count"), 1, 200, f"「{name}」particles 的 count")
    size = _number_of(raw.get("size"), f"「{name}」particles 的 size")
    if not 0.01 <= size <= 0.3:
        raise ValueError(f"「{name}」particles 的 size 要在 0.01~0.3 之间，收到 {size}")
    color = str(raw.get("color") or "&H00FFFFFF&")
    if not (color.startswith("&H") and color.endswith("&")):
        raise ValueError(f"「{name}」particles 的 color 要写成 &HBBGGRR&，收到 {color!r}")
    return ParticleSpec(
        count=count,
        size=size,
        color=color,
        blur=_int_of(raw.get("blur"), 0, 10, f"「{name}」particles 的 blur"),
        fall=_number_of(raw.get("fall"), f"「{name}」particles 的 fall"),
        drift=_number_of(raw.get("drift"), f"「{name}」particles 的 drift"),
        seed=_int_of(raw.get("seed"), 0, 9999, f"「{name}」particles 的 seed"),
        layers=_int_of(raw.get("layers") or 1, 1, 3, f"「{name}」particles 的 layers"),
        shape=_shape_of(raw.get("shape"), name),
        from_head=_flag_of(raw.get("from_head"), f"「{name}」particles 的 from_head"),
        trail=_number_of(raw.get("trail") or 0.0, f"「{name}」particles 的 trail"),
    )


def _shape_of(raw, name: str) -> str:
    shape = str(raw or "diamond")
    if shape not in ("diamond", "star"):
        raise ValueError(f"「{name}」particles 的 shape 只能写 diamond 或 star，收到 {shape!r}")
    return shape


def _texture_of(raw, name: str) -> TextureRef | None:
    """剪映粒子序列贴图（可选）。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"「{name}」的 texture 要是一个对象")
    texture_name = str(raw.get("name") or "").strip()
    if not texture_name:
        raise ValueError(f"「{name}」的 texture 缺 name（素材目录名）")
    return TextureRef(
        name=texture_name,
        frames=_int_of(raw.get("frames") or 1, 1, 600, f"「{name}」texture 的 frames"),
        pattern=str(raw.get("pattern") or "LZ_%05d.png"),
        scale=_number_of(raw.get("scale") or 1.3, f"「{name}」texture 的 scale"),
        aspect=_number_of(raw.get("aspect") or 1.0, f"「{name}」texture 的 aspect"),
        fade=_number_of(raw.get("fade") or 0.22, f"「{name}」texture 的 fade"),
        text_blur=_number_of(raw.get("text_blur") or 0.0, f"「{name}」texture 的 text_blur"),
        offset_x=_number_of(raw.get("offset_x") or 0.0, f"「{name}」texture 的 offset_x"),
        offset_y=_number_of(raw.get("offset_y") or 0.0, f"「{name}」texture 的 offset_y"),
        blur=_number_of(raw.get("blur") or 0.0, f"「{name}」texture 的 blur"),
    )


def _head_of(raw, name: str) -> HeadSpec | None:
    """扫光光头参数（可选）。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"「{name}」的 head 要是一个对象")
    color = str(raw.get("color") or "&H0000D7FF&")
    if not (color.startswith("&H") and color.endswith("&")):
        raise ValueError(f"「{name}」head 的 color 要写成 &HBBGGRR&，收到 {color!r}")
    window = _number_of(raw.get("window") or 0.65, f"「{name}」head 的 window")
    if not 0.2 <= window <= 1.0:
        raise ValueError(f"「{name}」head 的 window 要在 0.2~1.0 之间，收到 {window}")
    return HeadSpec(
        color=color,
        size=_number_of(raw.get("size") or 2.0, f"「{name}」head 的 size"),
        blur=_int_of(raw.get("blur") or 14, 0, 40, f"「{name}」head 的 blur"),
        alpha=_int_of(raw.get("alpha") or 64, 0, 255, f"「{name}」head 的 alpha"),
        window=window,
    )


def _int_of(raw, low: int, high: int, where: str) -> int:
    number = _number_of(raw, where)
    if not float(low) <= number <= float(high):
        raise ValueError(f"{where} 要在 {low}~{high} 之间，收到 {number}")
    return int(round(number))


def _flag_of(raw, where: str) -> bool:
    """布尔开关：不写 = False，写了就必须是 true/false。"""
    if raw is None:
        return False
    if not isinstance(raw, bool):
        raise ValueError(f"{where} 要写 true 或 false，收到 {raw!r}")
    return raw


def _tracks_of(raw, name: str, allow_empty: bool = False) -> dict[str, tuple[TrackKey, ...]]:
    if not isinstance(raw, dict) or (not raw and not allow_empty):
        raise ValueError(f"「{name}」没有 tracks（至少要有一条轨道）")
    unknown = set(raw) - set(TRACKS)
    if unknown:
        raise ValueError(
            f"「{name}」有不认识的轨道：{'、'.join(sorted(unknown))}。"
            f"支持的是：{'、'.join(TRACKS)}")
    return {track: _keys_of(track, raw[track], name) for track in TRACKS if track in raw}


def _keys_of(track: str, raw, name: str) -> tuple[TrackKey, ...]:
    if not isinstance(raw, list):
        raise ValueError(f"「{name}」的 {track} 轨道要是一个关键帧数组")
    keys = tuple(_key_of(track, item, name) for item in raw)
    if len(keys) < 2:
        raise ValueError(f"「{name}」的 {track} 轨道至少要有两个关键帧")
    if keys[0].at != 0.0:
        raise ValueError(f"「{name}」的 {track} 轨道第一帧要从 at=0 开始，收到 {keys[0].at}")
    if keys[-1].at != 1.0:
        raise ValueError(f"「{name}」的 {track} 轨道最后一帧要 at=1，收到 {keys[-1].at}")
    for before, after in zip(keys, keys[1:]):
        if after.at <= before.at:
            raise ValueError(
                f"「{name}」的 {track} 轨道时间点要从小到大："
                f"{before.at} 后面接了 {after.at}")
    return keys


def _key_of(track: str, raw, name: str) -> TrackKey:
    if not isinstance(raw, dict):
        raise ValueError(f"「{name}」的 {track} 轨道里每个关键帧要是对象")
    return TrackKey(
        at=_number_of(raw.get("at"), f"「{name}」{track} 的 at"),
        value=_number_of(raw.get("value"), f"「{name}」{track} 的 value"),
        ease=_ease_of(raw.get("ease"), track, name),
    )


def _ease_of(raw, track: str, name: str) -> tuple[float, float, float, float] | None:
    """缓动控制点：`[x1, y1, x2, y2]`，和 CSS cubic-bezier 一样。

    x 必须在 0~1（时间不能倒流），y 允许超出 —— 超过 1 就是"冲过头再回来"。
    """
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError(
            f"「{name}」{track} 的 ease 要写成 [x1,y1,x2,y2] 四个数，收到 {raw!r}")
    x1, y1, x2, y2 = [_number_of(item, f"「{name}」{track} 的 ease") for item in raw]
    if not (0.0 <= x1 <= 1.0 and 0.0 <= x2 <= 1.0):
        raise ValueError(
            f"「{name}」{track} 的 ease 里 x1/x2 要在 0~1 之间（时间不能倒流），"
            f"收到 {raw!r}")
    if any(abs(item) > EASE_Y_LIMIT for item in (y1, y2)):
        raise ValueError(
            f"「{name}」{track} 的 ease 里 y 的绝对值不能超过 {EASE_Y_LIMIT}，"
            f"收到 {raw!r}")
    return (x1, y1, x2, y2)


def _per_char_of(raw, name: str) -> PerChar | None:
    """逐字节奏。不写 = 整句动画。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"「{name}」的 per_char 要是一个对象，收到 {raw!r}")
    ratio = _ratio_of(raw.get("char_ratio", 0.5), f"「{name}」per_char.char_ratio")
    spread = _ratio_of(raw.get("spread", 0.5), f"「{name}」per_char.spread")
    if ratio <= 0:
        raise ValueError(f"「{name}」per_char.char_ratio 要大于 0，收到 {ratio}")
    if ratio + spread > 1.0001:
        raise ValueError(
            f"「{name}」逐字动画的 char_ratio + spread 不能超过 1，"
            f"否则最后一个字还没动完字幕就没了（收到 {ratio} + {spread}）")
    return PerChar(char_ratio=ratio, spread=spread)


def _names_of(raw, name: str) -> tuple[str, ...]:
    """剪映里的别名列表；不写就是空。"""
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(f"「{name}」的 jianying 要写成字符串数组，收到 {raw!r}")
    return tuple(item.strip() for item in raw if item.strip())


def _check_unique(presets: tuple[AnimationPreset, ...]) -> None:
    seen: set[str] = set()
    for preset in presets:
        if preset.id in seen:
            raise ValueError(f"动画预设 id 重复了：{preset.id}")
        seen.add(preset.id)


def _number_of(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} 要是一个数字，收到 {value!r}")
    return float(value)


def _non_negative_int(value, label: str) -> int:
    """非负整数。`policy.min_hold_frames` 新口径固定 0，不能再要求正整数。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} 要是一个非负整数，收到 {value!r}")
    return value


def _sec_of(value, fallback: Fraction, label: str,
            allow_zero: bool = False) -> Fraction:
    """秒数字段。用字符串转 Fraction，避免 0.2 变成 0.20000000000000001。

    只有 `policy.min_sec` 允许 0（新口径：动画最短就是 0 秒 = 不播）；
    默认时长、上限这些仍然必须是正数，写 0 照样报错。
    """
    if value in (None, ""):
        return fallback
    try:
        seconds = Fraction(str(value))
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{label} 要是秒数，收到 {value!r}") from exc
    if seconds < 0 or (seconds == 0 and not allow_zero):
        what = "不能小于 0" if allow_zero else "要大于 0"
        raise ValueError(f"{label} {what}，收到 {value!r}")
    return seconds


def _optional_sec_of(value, label: str) -> Fraction | None:
    """可选秒数（比如单个预设的时长上限）；不写就是 None。"""
    if value in (None, ""):
        return None
    return _sec_of(value, DEFAULT_SEC, label)


def _ratio_of(value, label: str) -> float:
    """0~1 的比例。超出范围要报清楚，别默默夹掉。"""
    number = _number_of(value, label)
    if not 0.0 <= number <= 1.0:
        raise ValueError(f"{label} 要是一个 0~1 的比例，收到 {value!r}")
    return number
