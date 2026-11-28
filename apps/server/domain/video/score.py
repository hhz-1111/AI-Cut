"""量化打分：把一次配镜结果跟"原片标准答案"对一遍，给出能比较的分数。

**这是开发时的尺子，不是产品功能。** 用户问过"打分给谁看"：不给你看、不上界面。
它只回答一件事——这次改动让配得更像原片了，还是更差了。用途：
  1. 预筛阈值（"像不像"）需要一个可复现的数字；
  2. 改提示词/换素材/扩库之后，自动指出哪条片子、哪一段退步了；
  3. 库长到几百条时，人眼保证不了没退化。

口径（跟预筛用的是同一套函数，不复制逻辑）：
  · 单段内容分 = 原片这一镜的相似度（60%）+ 这条片子的风格偏好（30%）+ 文案贴合（10%）
    文案贴合只占一成：它是词重合级别的粗信号，不是审美判断。
  · 整片风格分 = 挑中素材的思路分布 vs 这条片子原片思路分布，重合度（单独报，不重复加权）
  · 硬条件（铺满/循环/项目/时长/素材存在）不过 → 总分打折，不会被误读成"还行"
  · 总分 = 100 × 单段内容分（按帧数加权），硬条件失败 ×0.5
"""

from dataclasses import dataclass

from .match import MIN_PIECE_FRAMES, SegmentMatch, loopable
from .materials import MaterialProfile
from .project import Project, parent_of
from .retrieval import copy_score, reference_score, style_affinity
from .style import StyleProfile, StyleUnit

#: 单段里的三个分量。原片这一镜是标准答案，给最高；文案贴合最粗，只占一成。
REFERENCE_WEIGHT = 0.60
STYLE_WEIGHT = 0.30
COPY_WEIGHT = 0.10

#: 硬条件不过时总分打的折扣。不归零，是为了还能比较"哪次更差"。
CONSTRAINT_FAIL_FACTOR = 0.5


@dataclass(frozen=True)
class ScoreConfig:
    """打分权重。默认值先放这里；要调就传一份新的，别改业务代码。"""

    reference_weight: float = REFERENCE_WEIGHT
    style_weight: float = STYLE_WEIGHT
    copy_weight: float = COPY_WEIGHT
    constraint_fail_factor: float = CONSTRAINT_FAIL_FACTOR


@dataclass(frozen=True)
class MatchScore:
    """一个原片空镜镜头的得分 + 为什么扣分。"""

    start_frame: int
    end_frame: int
    strategy: str = ""
    mode: str = ""
    content: float = 0.0
    reference: float = 0.0
    copy: float = 0.0
    style: float = 0.0
    constraints: tuple[str, ...] = ()

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame

    @property
    def score(self) -> float:
        """0~100 的段得分。有硬伤打五折，避免"看起来还行"掩盖问题。"""
        value = 100 * self.content
        return round(value * (CONSTRAINT_FAIL_FACTOR if self.constraints else 1), 1)

    def to_dict(self) -> dict:
        return {
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "strategy": self.strategy,
            "mode": self.mode,
            "content": round(self.content, 3),
            "reference": round(self.reference, 3),
            "copy": round(self.copy, 3),
            "style": round(self.style, 3),
            "score": self.score,
            "constraints": list(self.constraints),
        }


@dataclass(frozen=True)
class FilmScore:
    """一条片子的得分。"""

    film: str
    project: str = ""
    content: float = 0.0
    style: float = 0.0
    total: float = 0.0
    fallback_segments: int = 0
    reuse_count: int = 0
    #: 配的素材大类 == 原片大类 的段数（用户 2026-11-08 口径②的核心指标）。
    source_category_matches: int = 0
    #: 参与统计的段数（原片有打标、也配上了素材的段）。
    source_category_checked: int = 0
    constraints: tuple[str, ...] = ()
    matches: tuple[MatchScore, ...] = ()

    @property
    def segments(self) -> int:
        return len(self.matches)

    @property
    def source_category_rate(self) -> float:
        if not self.source_category_checked:
            return 0.0
        return round(self.source_category_matches / self.source_category_checked, 3)

    def to_dict(self) -> dict:
        return {
            "film": self.film,
            "project": self.project,
            "segments": self.segments,
            "content": round(self.content, 3),
            "style": round(self.style, 3),
            "total": self.total,
            "fallback_segments": self.fallback_segments,
            "reuse_count": self.reuse_count,
            "source_category_matches": self.source_category_matches,
            "source_category_checked": self.source_category_checked,
            "source_category_rate": self.source_category_rate,
            "constraints": list(self.constraints),
            "matches": [item.to_dict() for item in self.matches],
        }


@dataclass(frozen=True)
class ScoreReport:
    """整批片子的得分汇总。"""

    films: tuple[FilmScore, ...] = ()
    overall: float = 0.0
    total_segments: int = 0
    fallback_rate: float = 0.0
    constraint_failures: int = 0
    source_category_matches: int = 0
    source_category_checked: int = 0

    def to_dict(self) -> dict:
        return {
            "overall": self.overall,
            "total_segments": self.total_segments,
            "fallback_rate": round(self.fallback_rate, 3),
            "constraint_failures": self.constraint_failures,
            "source_category_matches": self.source_category_matches,
            "source_category_checked": self.source_category_checked,
            "source_category_rate": (
                round(self.source_category_matches / self.source_category_checked, 3)
                if self.source_category_checked else 0.0),
            "films": [item.to_dict() for item in self.films],
        }


def score_film(film, units: list[StyleUnit], profiles: dict[str, MaterialProfile],
               style: StyleProfile, project: Project | None,
               config: ScoreConfig | None = None) -> FilmScore:
    """给一条配好的片子打分。units 是原片标准答案（按 start_frame 对回每段）。"""
    settings = config or ScoreConfig()
    by_start = {unit.start_frame: unit for unit in units}
    matches = [score_match(match, by_start.get(match.start_frame), profiles,
                           project, style, settings)
               for match in film.matches]
    total_frames = sum(item.frames for item in matches) or 1
    content = sum(item.content * item.frames for item in matches) / total_frames
    style_score = style_overlap(film.matches, profiles, style)
    issues = _unique(issue for item in matches for issue in item.constraints)
    reuse = _reuse_count(film.matches)
    source_hits, source_checked = _source_category_of(film.matches, by_start, profiles)
    total = 100 * content
    if issues:
        total *= settings.constraint_fail_factor

    return FilmScore(
        film=film.film, project=film.project,
        content=round(content, 3), style=round(style_score, 3), total=round(total, 1),
        fallback_segments=sum(1 for item in matches if item.mode.startswith("文案兜底")),
        reuse_count=reuse, constraints=tuple(issues), matches=tuple(matches),
        source_category_matches=source_hits, source_category_checked=source_checked)


def _source_category_of(matches, by_start, profiles) -> tuple[int, int]:
    """配的素材大类是否等于原片大类（按这一段的多数素材帧数判断）。"""
    hits = checked = 0
    for match in matches:
        unit = by_start.get(match.start_frame)
        if unit is None or not unit.strategy or not match.pieces:
            continue
        frames: dict[str, int] = {}
        for piece in match.pieces:
            profile = profiles.get(piece.asset_id)
            if profile is None:
                continue
            parent = parent_of(profile.group)
            frames[parent] = frames.get(parent, 0) + piece.frame_count
        if not frames:
            continue
        checked += 1
        if max(frames, key=frames.get) == unit.strategy:
            hits += 1
    return hits, checked


def score_match(match: SegmentMatch, unit: StyleUnit | None,
                profiles: dict[str, MaterialProfile], project: Project | None,
                style: StyleProfile, config: ScoreConfig | None = None) -> MatchScore:
    """一个镜头：按每一片素材的帧数加权，算"像不像原片 + 像不像这个剪辑人 + 接不接文案"。"""
    settings = config or ScoreConfig()
    issues: list[str] = []
    if not match.pieces:
        return MatchScore(match.start_frame, match.end_frame, match.strategy,
                          match.mode, constraints=("没配上素材",))
    if unit is None:
        issues.append("原片这一段没有标准答案（没打标/没检测到）")

    total = sum(piece.frame_count for piece in match.pieces) or 1
    reference = copy = style_fit = 0.0
    for piece in match.pieces:
        profile = profiles.get(piece.asset_id)
        if profile is None:
            issues.append(f"素材不存在或没画像：{piece.asset_id}")
            continue
        weight = piece.frame_count / total
        reference += _reference_of(unit, profile, project) * weight
        copy += _copy_of(unit, match.script_text, profile) * weight
        style_fit += style_affinity(profile, style) * weight
        issues += _piece_issues(piece, profile, project)

    if match.covered != match.frame_count:
        issues.append("没铺满")
    content = (settings.reference_weight * reference
               + settings.style_weight * style_fit
               + settings.copy_weight * copy)
    return MatchScore(match.start_frame, match.end_frame, match.strategy, match.mode,
                      content=round(content, 3), reference=round(reference, 3),
                      copy=round(copy, 3), style=round(style_fit, 3),
                      constraints=tuple(_unique(issues)))


def style_overlap(matches: tuple[SegmentMatch, ...],
                  profiles: dict[str, MaterialProfile],
                  style: StyleProfile) -> float:
    """挑中素材的思路分布，跟这条片子原片思路分布的"重合度"（0~1）。

    1 = 这个剪辑人爱用的那几类画面，我们都用上了；0 = 完全没用他惯用的思路。
    """
    if not style.units:
        return 1.0
    picked: dict[str, int] = {}
    for match in matches:
        for piece in match.pieces:
            profile = profiles.get(piece.asset_id)
            if profile is None:
                continue
            picked[profile.strategy or "其他"] = (
                picked.get(profile.strategy or "其他", 0) + piece.frame_count)
    total = sum(picked.values()) or 1
    names = set(picked) | set(style.strategy_share)
    return round(sum(min(picked.get(name, 0) / total, style.weight_of(name))
                     for name in names), 3)


def worst_segments(score: FilmScore, count: int = 3) -> list[MatchScore]:
    """扣分最多的几段 —— 改完提示词先看这些，不用整条片子重看。"""
    return sorted(score.matches, key=lambda item: item.score)[:count]


def summarize(films: list[FilmScore]) -> ScoreReport:
    """整批汇总。按段数加权，不按片子条数加权（长片权重更大）。"""
    if not films:
        return ScoreReport()
    total = sum(film.segments for film in films) or 1
    overall = sum(film.total * film.segments for film in films) / total
    fallback = sum(film.fallback_segments for film in films)
    failures = sum(1 for film in films for match in film.matches if match.constraints)
    return ScoreReport(films=tuple(films), overall=round(overall, 1),
                       total_segments=sum(film.segments for film in films),
                       fallback_rate=round(fallback / total, 3),
                       constraint_failures=failures,
                       source_category_matches=sum(film.source_category_matches for film in films),
                       source_category_checked=sum(film.source_category_checked for film in films))


def _reference_of(unit: StyleUnit | None, profile: MaterialProfile,
                  project: Project | None) -> float:
    if unit is None or project is None:
        return 0.0
    return reference_score(unit, profile, project)


def _copy_of(unit: StyleUnit | None, copy_text: str,
             profile: MaterialProfile) -> float:
    if unit is None:
        return 0.0
    return copy_score(unit, copy_text, profile)


def _piece_issues(piece, profile: MaterialProfile,
                  project: Project | None) -> list[str]:
    issues: list[str] = []
    if piece.frame_count < MIN_PIECE_FRAMES:
        issues.append("这一片太短")
    if not loopable(piece.frame_count, profile.frames):
        issues.append("循环太多")
    if project is not None and profile.project != project.id:
        issues.append(f"串项目：配了{profile.project or '库根'}的素材")
    if piece.src_in_frame and piece.src_in_frame + piece.frame_count > profile.frames:
        issues.append("错开位置越界")
    return issues


def _reuse_count(matches: tuple[SegmentMatch, ...]) -> int:
    assets = [piece.asset_id for match in matches for piece in match.pieces]
    return len(assets) - len(set(assets))


def _unique(items) -> list[str]:
    seen: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.append(item)
    return seen

