"""一条片子的分镜计划：原片每个空镜镜头 → 换成哪个分类的哪段素材。

前端要的是"这条片子怎么拆的、每一段用什么类别的空镜"，所以这里把配镜结果翻成
**给人看的结构**：原片空镜段（按原片镜头边界精确切）、每段画面、挑中的素材、分类。

分工：`matching.py` 挑素材（业务判断）；这里只把结果整理成前端可画的段（展示结构）。
"""

from dataclasses import dataclass

from .beats import SEGMENT_VERSION, count_lines
from .detector import DetectionResult
from .match import MATCH_RULE_VERSION
from .materials import MaterialProfile
from .matching import FilmMatch, note_warnings
# 合并短段的实现在 plan_merge.py（plan.py 已到 400 行上限，拆出去才放得下新规则）。
# 旧调用方一直从 plan 导入这几个名字，这里继续转出，不改调用方。
from .plan_merge import (  # noqa: F401
    DEFAULT_MAX_SEGMENT_SEC,
    DEFAULT_MIN_SEGMENT_SEC,
    merge_short_segments,
)
from .project import Project, parent_of
from .style import StyleUnit


@dataclass(frozen=True)
class PlanPiece:
    """一段素材落在成片哪几帧。"""

    asset_id: str
    filename: str = ""
    category: str = ""
    category_short: str = ""
    start_frame: int = 0
    end_frame: int = 0
    src_in_frame: int = 0

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class PlanSegment:
    """一个素材片：原片一段空镜的一部分，以及它被换成的那一条素材。"""

    start_frame: int
    end_frame: int
    script_text: str = ""
    scene: str = ""
    strategy: str = ""
    mode: str = ""
    category: str = ""
    category_short: str = ""
    pieces: tuple[PlanPiece, ...] = ()
    #: 属于哪个原片连续空镜块（外边界一帧不动；0 = 老计划没有这个信息）。
    block_start_frame: int = 0
    block_end_frame: int = 0
    #: 这一段覆盖几句话（`beats` 的 sentence_count）。
    sentences: int = 0
    #: 这一段文案理解的结果（说谁/说什么/推荐分类/理由），给人看"为什么配这类"。
    reading: dict | None = None
    #: 模型挑素材时给的理由（人话，方便核对它有没有按文案理解挑）。
    picks: tuple[dict, ...] = ()
    #: 文案纠错目标（"" = 没改）。给人看"为什么这段换到了另一个大类"。
    correction: tuple[str, str] = ()
    #: 这一段没配到素材的原因（"没读到文案"/"素材库里没有能用的空镜"）；老计划缺省空串。
    note: str = ""
    #: 这一条素材片覆盖了哪几个原片镜头（配镜单元的起点帧）。切点可能落在句子/均分
    #: 位置上，所以一条片会横跨两个镜头；空 = 老计划没有镜头信息。
    spans_units: tuple[int, ...] = ()

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame

    def to_dict(self, fps: float) -> dict:
        return {
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "start_sec": round(self.start_frame / fps, 2),
            "end_sec": round(self.end_frame / fps, 2),
            "duration_sec": round(self.frames / fps, 2),
            "block_start_frame": self.block_start_frame,
            "block_end_frame": self.block_end_frame,
            "sentences": self.sentences,
            "lines": self.sentences,
            "script": self.script_text,
            "scene": self.scene,
            "strategy": self.strategy,
            "mode": self.mode,
            "category": self.category,
            "category_short": self.category_short,
            "reading": self.reading or {},
            "picks": list(self.picks),
            "correction": ({"category": self.correction[0], "reason": self.correction[1]}
                           if self.correction else {}),
            "note": self.note,
            "spans_units": list(self.spans_units),
            "pieces": [{"asset_id": item.asset_id, "filename": item.filename,
                        "category": item.category, "category_short": item.category_short,
                        "start_frame": item.start_frame, "end_frame": item.end_frame,
                        "start_sec": round(item.start_frame / fps, 2),
                        "end_sec": round(item.end_frame / fps, 2),
                        "src_in_frame": item.src_in_frame}
                       for item in self.pieces],
        }


@dataclass(frozen=True)
class FilmPlan:
    """一条片子的完整分镜：结构 + 每个空镜段用了什么。"""

    project: str = ""
    total_frames: int = 0
    fps: float = 30.0
    segments: tuple[PlanSegment, ...] = ()
    #: 计划级提示（现在放"第 N 段没配到素材：原因"）。前端原样展示，空 = 没问题。
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "project": self.project,
            "total_frames": self.total_frames,
            "fps": self.fps,
            "total_sec": round(self.total_frames / self.fps, 2) if self.fps else 0,
            # 规则版本写进计划本身：最近方案快照（last_plans）没有这份记号就说明是旧规则
            # 产出的，加载时不能当成当前方案（见 plan_snapshot.is_fresh）。
            "segment_version": SEGMENT_VERSION,
            "match_rule_version": MATCH_RULE_VERSION,
            "segments": [item.to_dict(self.fps) for item in self.segments],
            "warnings": list(self.warnings),
        }


def units_from_detection(detection: DetectionResult,
                         cut_frames: tuple[int, ...] = ()) -> list[StyleUnit]:
    """原片空镜配镜单元：把每个建议区间**按原片镜头边界**切成段。

    这一步就是用户要的"按照原素材空镜时长精确切分"—— 每段的起止就是原片那个
    空镜镜头的起止，不按句子切、不按时长均分。
    cut_frames 是"文案强制换镜"的起止帧：即使落在同一个镜头里也要在这里断开，
    否则强制段会和相邻的正常段粘成一条（780-977 CTA 就是这样被带进来的）。
    """
    if not detection.shots:
        return [StyleUnit(frames=item.end_frame - item.start_frame,
                          start_frame=item.start_frame)
                for item in detection.replaceable]

    extra = sorted({int(frame) for frame in cut_frames})
    scene_by_start = {shot.start_frame: scene
                      for shot, scene in zip(detection.shots, detection.scenes)}
    units: list[StyleUnit] = []
    for interval in detection.replaceable:
        edges = [interval.start_frame]
        edges += [shot.start_frame for shot in detection.shots
                  if interval.start_frame < shot.start_frame < interval.end_frame]
        edges += [frame for frame in extra
                  if interval.start_frame < frame < interval.end_frame]
        edges.append(interval.end_frame)
        edges = sorted(set(edges))
        for start, end in zip(edges, edges[1:]):
            units.append(StyleUnit(scene=scene_by_start.get(start, ""),
                                   frames=end - start, start_frame=start))
    return units


def with_labels(units: list[StyleUnit], labels: list[dict]) -> list[StyleUnit]:
    """把模型打的思路/意图标签贴回单元上。条数对不上就原样返回（不猜）。"""
    if len(labels) != len(units):
        return units
    return [StyleUnit(text=unit.text, scene=unit.scene,
                      strategy=str(label.get("strategy", "")),
                      intents=tuple(label.get("intents") or []),
                      frames=unit.frames, start_frame=unit.start_frame)
            for unit, label in zip(units, labels)]


def build_plan(film: FilmMatch, project: Project, detection: DetectionResult,
               units: list[StyleUnit], profiles: dict[str, MaterialProfile],
               fps: float, readings: dict[int, dict] | None = None) -> FilmPlan:
    """相册：每个原片空镜段 + 它被换成了哪类/哪段素材。"""
    by_start = {unit.start_frame: unit for unit in units}
    reading_of = readings or {}
    segments = [_segment(match, by_start.get(match.start_frame), project, profiles,
                         reading_of.get(match.start_frame),
                         _spans_units(detection, match.start_frame, match.end_frame))
                for match in film.matches]
    return FilmPlan(project=project.id, total_frames=detection.total_frames,
                    fps=fps, segments=tuple(segments),
                    warnings=note_warnings(film.matches))


def _spans_units(detection: DetectionResult, start_frame: int,
                 end_frame: int) -> tuple[int, ...]:
    """这条素材片覆盖了哪几个原片镜头（配镜单元的起点帧）。

    切点现在优先落镜头边界、也可能落句子/均分位置，一条片会横跨两个镜头；记下来
    才能核对"这段的画面描述取的是哪一镜"，不再静默取起点那一镜。老检测结果没有
    shots 时返回空元组（不猜）。
    """
    return tuple(int(shot.start_frame) for shot in detection.shots
                 if shot.start_frame < end_frame and start_frame < shot.end_frame)


def _segment(match, unit: StyleUnit | None, project: Project,
             profiles: dict[str, MaterialProfile],
             reading: dict | None = None,
             spans_units: tuple[int, ...] = ()) -> PlanSegment:
    pieces: list[PlanPiece] = []
    frames_by_category: dict[str, int] = {}
    for piece in match.pieces:
        profile = profiles.get(piece.asset_id)
        category = profile.group if profile else ""
        pieces.append(PlanPiece(
            asset_id=piece.asset_id,
            filename=profile.filename if profile else piece.asset_id,
            category=category, category_short=project.label_of(category),
            start_frame=piece.start_frame, end_frame=piece.end_frame,
            src_in_frame=piece.src_in_frame))
        frames_by_category[category] = frames_by_category.get(category, 0) + piece.frame_count

    category = max(frames_by_category, key=frames_by_category.get) if frames_by_category else ""
    return PlanSegment(
        start_frame=match.start_frame, end_frame=match.end_frame,
        script_text=match.script_text,
        scene=unit.scene if unit else "",
        strategy=unit.strategy if unit else "",
        mode=match.mode,
        category=category, category_short=project.label_of(category),
        pieces=tuple(pieces),
        block_start_frame=_block_frame(unit, "block_start_frame"),
        block_end_frame=_block_frame(unit, "block_end_frame"),
        sentences=_sentence_count(unit),
        reading=dict(reading or {}),
        picks=tuple({"asset_id": pick.asset_id, "why": pick.why}
                    for pick in match.picks),
        correction=tuple(getattr(match, "correction", ()) or ()),
        note=str(getattr(match, "note", "") or ""),
        spans_units=tuple(spans_units))


def _block_frame(unit: StyleUnit | None, name: str) -> int:
    """素材片所属空镜块的首/尾帧；老 `beats` 产出的单元没有这两个字段，按 0 处理。"""
    return int(getattr(unit, name, 0) or 0) if unit is not None else 0


def _sentence_count(unit: StyleUnit | None) -> int:
    """这一段几句；老单元没有 `sentence_count` 就按 0（界面显示 0，不瞎猜）。"""
    return int(getattr(unit, "sentence_count", 0) or 0) if unit is not None else 0


def attach_segment_meta(plan: dict, detection: DetectionResult, captions,
                        lines_of: dict[int, int] | None = None, fps: float = 30.0,
                        hints: dict[int, str] | None = None) -> dict:
    """给计划补"这一段几句、属于原片哪一段空镜区间、文案更像哪个子类"。

    界面要显示"原片 N 段空镜区间 → 切成 M 段"；套用/排查也要知道每一段从哪个原片区间来。
    只往 dict 里加字段，不动已有字段。
    """
    intervals = list(detection.replaceable)
    plan["source_intervals"] = [
        {"start_frame": item.start_frame, "end_frame": item.end_frame,
         "shots": int(item.shots),
         "lines": count_lines(captions, item.start_frame, item.end_frame)}
        for item in intervals
    ]
    counts = lines_of or {}
    subtitles = hints or {}
    for segment in plan.get("segments") or []:
        start = int(segment.get("start_frame", 0))
        segment["lines"] = int(counts.get(start, segment.get("lines", 0) or 0))
        segment["sentences"] = int(segment.get("sentences") or segment["lines"] or 0)
        if not segment.get("block_start_frame") or not segment.get("block_end_frame"):
            block = _interval_at(intervals, start)
            if block is not None:
                segment["block_start_frame"] = int(block.start_frame)
                segment["block_end_frame"] = int(block.end_frame)
        segment["source_category"] = str(segment.get("strategy", ""))
        segment["category_parent"] = parent_of(str(segment.get("category", "")))
        segment["source_interval_index"] = _interval_index(intervals, start)
        segment["subcategory_hint"] = str(subtitles.get(start, ""))
    return plan


def _interval_at(intervals, frame: int):
    for item in intervals:
        if item.start_frame <= frame < item.end_frame:
            return item
    return None


def _interval_index(intervals, frame: int) -> int:
    for index, item in enumerate(intervals):
        if item.start_frame <= frame < item.end_frame:
            return index
    return -1

