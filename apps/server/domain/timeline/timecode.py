"""帧号 / 秒 / 时间码 的换算。全项目唯一的换算入口。

为什么用 Fraction：29.97fps 这类帧率用 float 表示会累积误差，
算到 3 分钟视频的第 5000 帧时能差出好几帧 —— 那就是音画不同步。
"""

from fractions import Fraction

DEFAULT_FPS = Fraction(30, 1)

# 可以直接写 "29.97" 的常用帧率，避免每次手算分数
COMMON_FPS = {
    "23.976": Fraction(24000, 1001),
    "24": Fraction(24, 1),
    "25": Fraction(25, 1),
    "29.97": Fraction(30000, 1001),
    "30": Fraction(30, 1),
    "50": Fraction(50, 1),
    "59.94": Fraction(60000, 1001),
    "60": Fraction(60, 1),
}


def parse_fps(value) -> Fraction:
    """把各种帧率写法统一成 Fraction。

    注意 29.97 这类值会被当成 NTSC 标准（30000/1001 = 29.97002997...），
    而不是精确的 2997/100。剪辑里说 29.97 永远是指前者，
    float 写出来的 29.97 是粗略值，不可能真要那个精确分数。

    数字和字符串走同一条路，所以 parse_fps(29.97) 和 parse_fps("29.97")
    结果完全一样 —— 这是故意的，免得两种写法给出两种帧率。
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value, 1)
    text = str(value).strip()
    if text in COMMON_FPS:
        return COMMON_FPS[text]
    if "/" in text:
        return Fraction(text)
    return Fraction(text)


def frame_to_sec(frame: int, fps: Fraction) -> Fraction:
    """帧号 → 秒。"""
    return Fraction(frame, 1) / fps


def sec_to_frame(sec, fps: Fraction) -> int:
    """秒 → 帧号。四舍五入，不截断 —— 截断会系统性偏小。"""
    return int(round(Fraction(sec) * fps))


def frame_to_ms(frame: int, fps: Fraction) -> int:
    """帧号 → 毫秒。给 UI 和数据库用，避免到处传 Fraction。"""
    return int(round(frame_to_sec(frame, fps) * 1000))


def ms_to_frame(ms: int, fps: Fraction) -> int:
    """毫秒 → 帧号。"""
    return sec_to_frame(Fraction(ms, 1000), fps)


def format_timecode(frame: int, fps: Fraction) -> str:
    """帧号 → "HH:MM:SS:FF"。FF 是这一秒里的第几帧，从 0 开始。"""
    total_sec = frame_to_sec(frame, fps)
    whole = int(total_sec)
    hours, rem = divmod(whole, 3600)
    minutes, seconds = divmod(rem, 60)
    sub_frame = int(round((total_sec - whole) * fps))
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}:{sub_frame:02d}"


def parse_timecode(text: str, fps: Fraction) -> int:
    """解析时间码 → 帧号。

    接受四种写法，因为剪辑师这几种都会用：
        "12.5"          12.5 秒
        "00:12"         0 分 12 秒
        "01:30:00"      1 小时 30 分
        "00:00:12:15"   12 秒 15 帧
    """
    text = text.strip()
    if not text:
        raise ValueError("时间码是空的")

    if ":" not in text:
        return sec_to_frame(Fraction(text), fps)

    parts = text.split(":")
    if len(parts) == 2:
        minutes, seconds = _to_parts(parts, text)
        return sec_to_frame(Fraction(minutes * 60) + seconds, fps)

    if len(parts) == 3:
        hours, minutes, seconds = _to_parts(parts, text)
        return sec_to_frame(Fraction(hours * 3600 + minutes * 60) + seconds, fps)

    if len(parts) == 4:
        hours, minutes, seconds, sub_frame = _to_parts(parts, text)
        base = sec_to_frame(Fraction(hours * 3600 + minutes * 60) + seconds, fps)
        return base + int(sub_frame)

    raise ValueError(f"看不懂这个时间码：{text}")


def _to_parts(parts: list[str], origin: str) -> list[Fraction]:
    try:
        return [Fraction(p) for p in parts]
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"看不懂这个时间码：{origin}") from exc
