"""把原片空镜块切成若干条素材片（每条 2~4.5 秒）的配镜单元。

纯函数：只吃 `StyleUnit` / `Caption` / 配置，不碰文件、不调模型、不读时间轴。

两条硬约束（`docs/BROLL_PLAN_MERGED.md` §4）：
  · 只在原片空镜区间内部切，**不新增区间**（口播画面里绝不插空镜）；
  · 块内切点：**镜头边界优先**（画面换了才换素材，见 doc-A B2/B4），句子/上屏行兜底，
    按帧均分最后（凑不出 2~4.5 秒的合法条数时才用）。

两种模式：
  · 不传 `intervals`（老行为）：按镜头/按句切，一个镜头一段；
  · 传 `intervals`：在**整块原片空镜内跨镜头**切，块时长 <4 秒→1 条、
    4~8 秒→2 条、8~13.5 秒→3 条、更长按 ceil(秒/4.5) 条；每条 2.0~4.5 秒。
"""

from dataclasses import dataclass

from .pieces import split_blocks
from .script import JOINER, Caption
from .style import StyleUnit

#: 分段规则版本。规则/默认值一变就 +1 —— 计划缓存靠它失效。
#: 2026-11-14 +1：块内按句子切 2~3 条素材片（老版本按镜头/按句切成很多小段）。
#: 2026-11-20 +1：单条硬上限 5.0→4.5 秒、长块允许切 4 条（14.37 秒不再切出 4.8 秒）。
#: 2026-11-22 4→5：块内切点改为"镜头边界优先"（pieces._cuts_of），旧计划缓存必须失效。
#: 计划缓存 key 的 segment 指纹取这个值，所以 +1 后重新分析会重算、不用清缓存。
SEGMENT_VERSION = "5"



@dataclass(frozen=True)
class SegmentConfig:
    """分段参数。生产从 `config/app.json` 的 `segment` 块读（见 `from_mapping`）。"""

    #: shot = 老行为（一个镜头一段）；sentence = 按句切。代码默认 shot，app.json 显式开 sentence。
    mode: str = "shot"
    #: 目标几句一段；允许 min~max 浮动；硬上限 hard（超过必拆）。
    target_lines: int = 2
    min_lines: int = 1
    max_lines: int = 3
    hard_max_lines: int = 4
    #: 单句短于这个秒数就不许单独成段（并进邻居）。
    min_line_sec: float = 1.5
    #: 一段短于这个秒数就并进邻居。
    min_segment_sec: float = 1.2
    #: 3 句段超过这个秒数就按 2+1 拆（那 1 句本身够长时）。
    max_group_sec: float = 4.5

    @classmethod
    def from_mapping(cls, values) -> "SegmentConfig":
        """从配置字典读；缺项/坏值用默认值，不抛异常（配置坏了不该让分析跑不起来）。"""
        values = values if isinstance(values, dict) else {}
        target = _int(values.get("target_lines"), cls.target_lines, 1, 8)
        min_lines = _int(values.get("min_lines"), cls.min_lines, 1, target)
        max_lines = _int(values.get("max_lines"), cls.max_lines, min_lines, 8)
        hard = _int(values.get("hard_max_lines"), cls.hard_max_lines, max_lines, 8)
        return cls(
            mode=_mode(values.get("mode"), cls.mode),
            target_lines=target,
            min_lines=min_lines,
            max_lines=max_lines,
            hard_max_lines=hard,
            min_line_sec=_float(values.get("min_line_sec"), cls.min_line_sec, 0.0),
            min_segment_sec=_float(values.get("min_segment_sec"), cls.min_segment_sec, 0.0),
            max_group_sec=_float(values.get("max_group_sec"), cls.max_group_sec, 0.0),
        )


@dataclass(frozen=True)
class LineSpan:
    """一条字幕在画面上的起止（半开区间）。"""

    start_frame: int
    end_frame: int
    text: str = ""

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame

    def seconds(self, fps: float) -> float:
        return self.frames / fps if fps > 0 else 0.0


def split_units_by_lines(units: list[StyleUnit], captions,
                         fps: float, config: SegmentConfig | None = None,
                         intervals=None, grouper=None
                         ) -> tuple[list[StyleUnit], dict[int, int]]:
    """把配镜单元切成素材片。

    不传 `intervals`：旧行为（按镜头/按句切，一个镜头一段）。
    传了 `intervals`（检测出的原片空镜块）：**在整块内跨镜头按句子切**，
    返回的每个 `StyleUnit` 就是一条素材片，带 `block_start_frame` 等字段。

    返回 `(新单元列表, {起始帧: 这一段几句})`。子单元继承父镜头的画面描述和原片大类
    （打标仍按镜头做，不重复调模型）。
    """
    settings = config or SegmentConfig()
    if intervals is None:
        return _split_within_shots(units, captions, fps, settings)
    return split_blocks(units, captions, fps, intervals, grouper)


def _split_within_shots(units: list[StyleUnit], captions, fps: float,
                        settings: SegmentConfig
                        ) -> tuple[list[StyleUnit], dict[int, int]]:
    """老行为：每个镜头单独按字幕行切成句级单元。"""
    lines = _spans(captions)
    result: list[StyleUnit] = []
    count_of: dict[int, int] = {}

    for unit in units:
        pieces = _pieces_of(unit, lines, fps, settings)
        for piece, count in pieces:
            result.append(piece)
            count_of[piece.start_frame] = count
    return result, count_of


def check_source_invariants(source_intervals, units) -> list[str]:
    """检查"段必须完整落在某一个原片区间内"（I1~I3）。

    返回问题列表，空 = 通过。纯检查，不改数据；接口可以把它写进 warnings。
    """
    intervals = sorted((int(start), int(end)) for start, end in source_intervals)
    problems: list[str] = []
    for unit in units:
        start, end = unit.start_frame, unit.end_frame
        if end <= start:
            problems.append(f"段 {start}-{end} 长度为 0")
            continue
        inside = [span for span in intervals if span[0] <= start and end <= span[1]]
        if len(inside) != 1:
            problems.append(f"段 {start}-{end} 不在原片空镜区间内（或跨了两个区间）")
    return problems


def count_lines(captions, start_frame: int, end_frame: int) -> int:
    """区间里有几条带字的字幕（有交叠就算）。给计划里的"这段几句"用。"""
    return sum(1 for line in _spans(captions)
               if line.text and line.start_frame < end_frame
               and start_frame < line.end_frame)


def _spans(captions) -> list[LineSpan]:
    return [LineSpan(start_frame=int(item.start_frame), end_frame=int(item.end_frame),
                     text=str(item.text or ""))
            for item in captions
            if isinstance(item, Caption) and item.end_frame > item.start_frame]


def _pieces_of(unit: StyleUnit, lines: list[LineSpan], fps: float,
               settings: SegmentConfig) -> list[tuple[StyleUnit, int]]:
    """一个镜头单元 → 若干句级单元。"""
    if settings.mode != "sentence" or unit.frames <= 0:
        return [(unit, _lines_inside(lines, unit.start_frame, unit.end_frame))]

    start, end = unit.start_frame, unit.end_frame
    texted = [line for line in lines
              if line.text and line.start_frame >= start and line.end_frame <= end]
    if not texted:
        return [(unit, _lines_inside(lines, start, end))]

    groups = _groups(texted, fps, settings)
    pieces: list[tuple[StyleUnit, int]] = []
    for index, group in enumerate(groups):
        # **首尾必须补满原区间**：跨镜头/跨区间边界的那半句会被丢掉，
        # 不补的话那几帧还是原片画面，成片里空镜之间就会闪一下原片（用户报的跳帧）。
        piece_start = start if index == 0 else group[0].start_frame
        piece_end = end if index == len(groups) - 1 else _group_end(groups, index)
        pieces.append((_unit_of(unit, group, piece_end, fps, piece_start), len(group)))
    return pieces


def _groups(lines: list[LineSpan], fps: float, settings: SegmentConfig
            ) -> list[list[LineSpan]]:
    """按目标句数分组，再处理余数/3 句/最短段。"""
    chunks = [lines[index:index + settings.target_lines]
              for index in range(0, len(lines), settings.target_lines)]
    chunks = _merge_tail(chunks, fps, settings)
    chunks = [_split_long_three(chunk, fps, settings) for chunk in chunks]
    chunks = [part for chunk in chunks for part in chunk]
    return _merge_short(chunks, fps, settings)


def _merge_tail(chunks: list[list[LineSpan]], fps: float,
                settings: SegmentConfig) -> list[list[LineSpan]]:
    """最后只剩 1 句时：够长就单独成段，不够长并进前一组。"""
    if len(chunks) < 2 or len(chunks[-1]) != 1:
        return chunks
    single = chunks[-1][0]
    previous = chunks[-2]
    if single.seconds(fps) >= settings.min_line_sec:
        return chunks
    if len(previous) < settings.hard_max_lines:
        previous.extend(chunks.pop())
    return chunks


def _split_long_three(chunk: list[LineSpan], fps: float,
                      settings: SegmentConfig) -> list[list[LineSpan]]:
    """3 句段太长（> max_group_sec）就按 2+1 拆，前提是最后那句自己够长。"""
    if len(chunk) < 3 or _span_sec(chunk, fps) <= settings.max_group_sec:
        return [chunk]
    last = chunk[-1]
    if last.seconds(fps) < settings.min_line_sec:
        return [chunk]
    return [chunk[:-1], chunk[-1:]]


def _merge_short(chunks: list[list[LineSpan]], fps: float,
                 settings: SegmentConfig) -> list[list[LineSpan]]:
    """短于一秒多的段并进邻居；合并后不能超过硬上限。"""
    index = 0
    while index < len(chunks):
        chunk = chunks[index]
        if len(chunks) == 1 or _span_sec(chunk, fps) >= settings.min_segment_sec:
            index += 1
            continue
        if index > 0 and len(chunks[index - 1]) + len(chunk) <= settings.hard_max_lines:
            chunks[index - 1].extend(chunk)
            chunks.pop(index)
            index = max(0, index - 1)
            continue
        if index + 1 < len(chunks) and len(chunk) + len(chunks[index + 1]) <= settings.hard_max_lines:
            chunks[index + 1][:0] = chunk
            chunks.pop(index)
            continue
        index += 1
    return chunks


def _unit_of(unit: StyleUnit, group: list[LineSpan], end_frame: int,
             fps: float, start_frame: int | None = None) -> StyleUnit:
    start = group[0].start_frame if start_frame is None else start_frame
    texts = [line.text for line in group if line.text]
    return StyleUnit(
        text=JOINER.join(texts),
        scene=unit.scene,
        strategy=unit.strategy,
        intents=unit.intents,
        frames=max(1, end_frame - start),
        start_frame=start,
    )


def _group_end(groups: list[list[LineSpan]], index: int) -> int:
    """一组覆盖到哪：下一组第一句的起点（把中间没字的空档也算进来），最后一组到句中。"""
    if index + 1 < len(groups):
        return groups[index + 1][0].start_frame
    return groups[index][-1].end_frame


def _span_sec(group: list[LineSpan], fps: float) -> float:
    return (group[-1].end_frame - group[0].start_frame) / fps if fps > 0 else 0.0


def _lines_inside(lines: list[LineSpan], start_frame: int, end_frame: int) -> int:
    return sum(1 for line in lines
               if line.text and line.start_frame < end_frame and start_frame < line.end_frame)


def _mode(value, default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in ("shot", "sentence") else default


def _int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, low), high)


def _float(value, default: float, low: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(number, low)

