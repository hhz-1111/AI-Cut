"""找屏幕上字幕"什么时候换的" —— 本地逐帧比像素，不用问模型。

**为什么需要它**：字幕的时间轴要精确到帧。原来每 1.5 秒问一次模型"屏幕上是啥字"，
然后拿那次采样的帧号当字幕的起点 —— 实测字幕起点最多晚了 53 帧（**1.77 秒**），
烧出来完全跟不上音频。

**两条线一起用，切换点取并集**（只改其中一条会丢东西，见下）：
- 窄带硬切：老办法，字幕条只取 64%~80% 那条，相邻帧平均差超过阈值就算换了。
  硬切、整句替换它最灵，而且**这是线上跑了很久的基线，不动**。
- 宽带渐变：字幕条放宽到 36%~86%，比"隔 10 帧之前的画面"的累计变化。
  换字带淡入淡出时相邻两帧只差 1~3，老办法看不出来；隔 10 帧累计再看就够了。
  宽带还顺手解决了另一个坑：**字幕不一定在 64%~80% 那条**（v06 中间插的那段广告
  字幕在 48%~53%），窄带里那一段是空的，老办法只能被场景切换牵着走。

两条线都只报"切换点"，区间由 `caption_intervals` 拼；区间数和句子数对不上时
宁可多一段也不合并 —— 合并会让中间那几帧读到另一句，时间轴就错位了。

注意：它会把片头里那些大字也一起找出来（那也算字幕），上层按调用方给的范围过滤。
"""

import subprocess

import numpy as np

from ..media import find_ffmpeg, probe

#: 老检测器用的窄字幕带（占画面高的比例）。实测口播字幕的字身在 70~75% 高度上，
#: 取 64%~80% 正好框住整个字，又不会把下面那行免责小字带进来（那行一直在变）。
BAND_TOP_RATIO = 0.64
BAND_BOTTOM_RATIO = 0.80

#: 新检测器用的宽字幕带。字幕不总在同一条高度上（v06 里插的广告段在 48%~53%），
#: 下沿留在 86% 是为了不把底部免责小字框进来（那行有些片子会滚动）。
WIDE_BAND_TOP_RATIO = 0.36
WIDE_BAND_BOTTOM_RATIO = 0.86

#: 抽成多大来比。够大能分清"换了字"，够小才快（老办法每帧才 1600 个数）
STRIP_WIDTH = 96
STRIP_HEIGHT = 17

#: 逐帧平均差值超过它就认为字幕换了。实测：切换处 10~40，字幕静止时 <2
CHANGE_THRESHOLD = 6.0

#: 老检测器里，换字时会有几帧淡入淡出，这么近的切换点合成一个
MERGE_FRAMES = 4

#: 两条线的切换点合到一起时用更宽的距离：宽带那条在渐变里挑出来的点，
#: 可能比窄带那条早几帧。不合并就会在两刀之间留一个十来帧的"假短句"。
UNION_MERGE_FRAMES = 10

#: 比这还短的一段当噪声扔掉（纯淡入淡出，没停住）
MIN_HOLD_FRAMES = 6

#: 交给模型读的段，短于这个帧数也扔掉。两帧不到的画面连字都没稳定，
#: 让它占一次模型调用（一批 3 张就少一个位置）不划算。
MIN_CAPTION_FRAMES = 2

#: 宽带上"像字幕的行"：一帧里这么亮的像素要占到行宽的 6% 以上。
#: 字幕是白字（黄字的描边也是白的），背景亮块要么不够亮、要么铺不满一整行。
BRIGHT_LEVEL = 240
ROW_DENSITY_RATIO = 0.06
MIN_ROW_BAND = 2

#: 单个像素差超过它算"变了"。换字是字压着背景/字压着字，差得很大（>50）；
#: 人物走动只让背景差 10~30，用这个门槛能把两者分开。
STRONG_DIFF = 50

#: 隔多少帧取"参考帧"。渐变切换要 10~30 帧，相邻帧的差太小，隔 10 帧累计才看得出来。
LAG_FRAMES = 10

#: 跟参考帧的累计变化超过它，才算"正在换字"
ACTIVE_RATIO = 0.06

#: 换完停住的新画面，跟换之前的画面差超过它才算"真换字"（淡出又淡回同一句不算）
SWITCH_RATIO = 0.06

#: 新检测器自己报的切换点，这么近的算同一次（过渡里会连着冒好几个尖峰）
MIN_SWITCH_GAP = 8

#: 这么多帧以内的"正在变"算同一次过渡（淡入淡出中间会断一两帧）
WINDOW_GAP = 6


def caption_intervals(video, start_frame: int = 0,
                      end_frame: int = 0) -> list[tuple[int, int]]:
    """字幕的每一段 `[起, 止)`，半开区间。

    太短的段（纯淡入淡出）扔掉；第一段和最后一段按给定的范围收边。

    ⚠️ **不跨 gap 合并相邻段**：两段之间如果夹着一次短暂淡入淡出，
    被合并成一段后，中间那几帧会被当成"同一句字幕"送去读 ——
    读回来的是另一句，时间轴就错位了。宁可多一段也不合并。
    """
    info = probe(video)
    first = max(int(start_frame), 0)
    last = int(end_frame) or info.frame_count
    if last <= first:
        return []

    edges = [first] + [frame for frame in switch_frames(video, info) if first < frame < last]
    edges.append(last)
    return _tidy([(left, right) for left, right in zip(edges, edges[1:])
                  if right - left >= MIN_HOLD_FRAMES])


def switch_frames(video, info=None) -> list[int]:
    """屏幕上字幕换了的那些帧号（从 0 起算）。

    硬切交给窄带老办法，渐变换字和窄带框不到的字幕交给宽带新办法，取并集。
    两条线都在这里收口，上层只看到"切换点"这一个概念。
    """
    info = info or probe(video)
    abrupt = _abrupt_switches(_strip(video, info))
    gradual = find_caption_switches(_wide_strip(video, info))
    return _merge_frames(abrupt + gradual, UNION_MERGE_FRAMES)


def find_caption_switches(strips) -> list[int]:
    """宽字幕带上"字换了"的帧号。纯计算：只吃 `(帧, 行, 列)` 的灰度数组。

    做法：先按帧找出"像一整行字幕"的行，再比"隔 LAG_FRAMES 帧之前的画面"
    在这些行上变了多少 —— 渐变淡入淡出靠这个累计才看得出来。
    变了之后要确认停住的新画面跟动之前的确实不一样（淡出又淡回来不算换字），
    位置取过渡里相邻两帧差得最狠的那一帧；纯渐变没台阶时退半步取过渡中点。
    """
    count = len(strips)
    if count < LAG_FRAMES + 2:
        return []

    bands = _text_bands(strips)
    lagged = _lag_changes(strips, bands)
    stepped = _step_changes(strips, bands)

    found: list[int] = []
    for start, end in _hot_windows(lagged):
        if not _settled(strips, bands, start, end):
            continue
        peak = _peak_frame(stepped, start, end)
        if found and peak - found[-1] < MIN_SWITCH_GAP:
            continue
        found.append(peak)
    return found


def _merge_frames(points, distance: int) -> list[int]:
    """挨得太近的切换点合成一个：淡入淡出/入场缩放会连着冒出好几个尖峰。"""
    merged: list[int] = []
    for frame in sorted(int(point) for point in points):
        if merged and frame - merged[-1] < distance:
            continue
        merged.append(frame)
    return merged


def _abrupt_switches(frames: np.ndarray) -> list[int]:
    """老办法：相邻帧平均差超过 CHANGE_THRESHOLD 就是换了字（硬切最灵）。"""
    if len(frames) < 2:
        return []

    # 必须先转 int16：uint8 直接相减会回绕，静止画面也能算出几十的差
    diff = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2))
    found: list[int] = []
    for index, value in enumerate(diff):
        if value <= CHANGE_THRESHOLD:
            continue
        frame = index + 1
        if found and frame - found[-1] <= MERGE_FRAMES:
            continue
        found.append(int(frame))
    return found


def _text_bands(strips: np.ndarray) -> np.ndarray:
    """`(帧, 行, 列)` 灰度 → `(帧, 行)` 布尔：这一帧里哪些行像一整行字幕。"""
    dense = (strips >= BRIGHT_LEVEL).mean(axis=2) >= ROW_DENSITY_RATIO
    return np.stack([_solid_rows(rows) for rows in dense])


def _solid_rows(rows: np.ndarray) -> np.ndarray:
    """把连续成片、至少 MIN_ROW_BAND 行的亮行留下 —— 单个亮行是噪声。"""
    keep = np.zeros(len(rows), dtype=bool)
    start = None
    for index, flag in enumerate(list(rows) + [False]):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            if index - start >= MIN_ROW_BAND:
                keep[start:index] = True
            start = None
    return keep


def _row_change(first, second, rows_first, rows_second) -> float:
    """两帧在"字幕行"上差异很大的像素占比。"""
    rows = rows_first | rows_second
    if not rows.any():
        return 0.0
    diff = np.abs(first[rows].astype(np.int16) - second[rows].astype(np.int16))
    return float((diff > STRONG_DIFF).mean())


def _lag_changes(strips, bands) -> np.ndarray:
    """每帧相对 LAG_FRAMES 帧之前的累计变化 —— 渐变换字在这一列上才够大。"""
    return np.array([_row_change(strips[frame], strips[frame - LAG_FRAMES],
                                 bands[frame], bands[frame - LAG_FRAMES])
                     for frame in range(LAG_FRAMES, len(strips))])


def _step_changes(strips, bands) -> np.ndarray:
    """相邻两帧的变化，用来在过渡里挑"最狠的那一帧"当切换点。"""
    return np.array([_row_change(strips[frame], strips[frame - 1],
                                 bands[frame], bands[frame - 1])
                     for frame in range(1, len(strips))])


def _hot_windows(lagged) -> list[list[int]]:
    """把"正在变"的帧连成一段段过渡窗口，帧号还原成原片帧号。"""
    windows: list[list[int]] = []
    for offset, value in enumerate(lagged):
        if value <= ACTIVE_RATIO:
            continue
        frame = offset + LAG_FRAMES
        if windows and frame - windows[-1][1] <= WINDOW_GAP:
            windows[-1][1] = frame
        else:
            windows.append([frame, frame])
    return windows


def _settled(strips, bands, start: int, end: int) -> bool:
    """过渡前和过渡后的画面是不是真不一样（不一样才算换了字，不然只是动画）。"""
    before = max(start - LAG_FRAMES, 0)
    after = min(end + LAG_FRAMES, len(strips) - 1)
    return _row_change(strips[before], strips[after], bands[before], bands[after]) > SWITCH_RATIO


def _peak_frame(stepped, start: int, end: int) -> int:
    """过渡里最狠的那一帧；纯渐变没有明显台阶时，取过渡中点。"""
    lo = max(start - LAG_FRAMES, 1)
    hi = min(end + LAG_FRAMES, len(stepped))
    slice_ = stepped[lo - 1:hi]
    if not len(slice_) or float(slice_.max()) <= ACTIVE_RATIO:
        return (start + end) // 2
    return lo + int(np.argmax(slice_))


def _tidy(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """丢掉短于 MIN_CAPTION_FRAMES 的碎片、去掉起止完全相同的重复段。"""
    seen: set[tuple[int, int]] = set()
    kept: list[tuple[int, int]] = []
    for start, end in intervals:
        if end - start < MIN_CAPTION_FRAMES or (start, end) in seen:
            continue
        seen.add((start, end))
        kept.append((start, end))
    return kept


def _strip(video, info) -> np.ndarray:
    """整片的"窄字幕条"：老检测器用，每帧一个小灰度图。"""
    width, height = info.video.width, info.video.height
    top = int(height * BAND_TOP_RATIO)
    band = max(int(height * (BAND_BOTTOM_RATIO - BAND_TOP_RATIO)), 1)
    return _read_gray(video, f"crop={width}:{band}:0:{top},"
                             f"scale={STRIP_WIDTH}:{STRIP_HEIGHT}",
                      STRIP_HEIGHT)


def _wide_strip(video, info) -> np.ndarray:
    """整片的"宽字幕条"：字幕可能出现的高度都框进来，行高按画面比例算。"""
    width, height = info.video.width, info.video.height
    top = int(height * WIDE_BAND_TOP_RATIO)
    band = max(int(height * (WIDE_BAND_BOTTOM_RATIO - WIDE_BAND_TOP_RATIO)), 1)
    rows = max(int(round(band * STRIP_WIDTH / width)), MIN_ROW_BAND + 1)
    return _read_gray(video, f"crop={width}:{band}:0:{top},scale={STRIP_WIDTH}:{rows}", rows)


def _read_gray(video, filters: str, rows: int) -> np.ndarray:
    """按滤镜图抽成每帧一张小灰度图，形状 `(帧, 行, 列)`。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-i", str(video),
               "-vf", filters, "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    raw = subprocess.run(command, capture_output=True, check=True).stdout

    per = STRIP_WIDTH * rows
    count = len(raw) // per
    return np.frombuffer(raw[:count * per], dtype=np.uint8).reshape(count, rows, STRIP_WIDTH)
