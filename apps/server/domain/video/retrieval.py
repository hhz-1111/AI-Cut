"""素材库预筛：从**这个项目的专属库**里筛出 ~20 条候选，再交给模型挑。

两套口径，用 `PrefilterConfig.scope_mode` 切：

- **hard**（2026-11-08 口径，`:3.3`）：原片大类是硬边界（候选池 = 该大类 scope）；
  文案只纠错，命中白名单才把目标大类并进来；有纠错目标时纠错 scope 说了算。
- **soft**（2026-11-22 口径，3.4）：意图层定目标大类（纠错 → 文案倾向 → 原片兜底），
  但**不硬砍候选池**；检索层用原片画面描述比素材画像排序，分类命中只加分。

软边界拆在 `retrieval_soft.py`（定类/画面分）和 `retrieval_text.py`（文字相似度）里，
候选打分/排序拆在 `retrieval_score.py` 里；这里只做"从哪出候选、哪些不能用"的编排
—— 一个文件一个理由（AGENTS §2.3）。全是纯计算，不花钱、可复现、能单独测。
"""

from dataclasses import dataclass, replace

from .copy_correction import blocked_categories
from .copy_reading import CopyReading, correction_of
from .materials import MaterialProfile
from .match import MIN_PIECE_FRAMES
from .project import Project
from .retrieval_score import (
    COPY_WEIGHT,
    PRIOR_WEIGHT,
    REFERENCE_WEIGHT,
    SOFT_CATEGORY_WEIGHT,
    SOFT_COPY_WEIGHT,
    SOFT_SCENE_WEIGHT,
    SOFT_STYLE_WEIGHT,
    SOFT_SUBCATEGORY_WEIGHT,
    STYLE_WEIGHT,
    SUBCATEGORY_WEIGHT,
    RankedCandidate,
    best_reference,
    rank_with_quota,
    score_candidate,
)
from .retrieval_soft import (family_or_safe, hard_mode_text, intent_targets,
                             soft_mode_text, stable_order)
from .retrieval_text import (
    category_allowed,
    copy_score,  # noqa: F401 —— 老调用方（score.py/测试）从 retrieval 导入，保留对外名字
    reference_score,  # noqa: F401 —— 同上
    strategy_similarity,  # noqa: F401 —— 老测试/调用方从 retrieval 导入它，保留对外名字
    style_affinity,  # noqa: F401 —— 同上
    text_overlap,  # noqa: F401 —— 同上
)
from .style import StyleProfile

#: 进提示词的候选数量。模型最后只要 6 个，留 3 倍余量让它有的挑。
DEFAULT_LIMIT = 20

#: 原片相似度低于这个值，就当"库里没有同思路的"，切成文案兜底。
FALLBACK_THRESHOLD = 0.35

SCOPE_MODES = ("soft", "hard")


@dataclass(frozen=True)
class PrefilterConfig:
    """预筛参数。默认值先放这里；要调就传一份新的进来，别改业务代码。"""

    limit: int = DEFAULT_LIMIT
    fallback_threshold: float = FALLBACK_THRESHOLD
    prior_weight: float = PRIOR_WEIGHT
    reference_weight: float = REFERENCE_WEIGHT
    copy_weight: float = COPY_WEIGHT
    subcategory_weight: float = SUBCATEGORY_WEIGHT
    style_weight: float = STYLE_WEIGHT
    #: 跨片子去重后如果只剩这么点候选，就放宽（库不够时不能把片子配死）。
    min_pool_after_avoid: int = 3
    #: 候选池口径。默认 soft（3.4 新口径）；出问题一键回 hard 就是改这一个值。
    #: 见 `docs/plans/IMPL_PLAN_2026-11-21.md` §3.4 / §6 回滚表。
    scope_mode: str = "soft"
    #: 文案强制换镜段用：目标分类一条都没有时也不许放宽到全项目（硬过滤到底）。
    strict_required: bool = False
    #: soft 模式五项权重；hard 模式用上面那组，互不影响（回滚要字节级一致）。
    soft_category_weight: float = SOFT_CATEGORY_WEIGHT
    soft_scene_weight: float = SOFT_SCENE_WEIGHT
    soft_copy_weight: float = SOFT_COPY_WEIGHT
    soft_subcategory_weight: float = SOFT_SUBCATEGORY_WEIGHT
    soft_style_weight: float = SOFT_STYLE_WEIGHT


def prefilter(unit, copy_text: str, profiles: list[MaterialProfile],
              style: StyleProfile, project: Project | None,
              config: PrefilterConfig | None = None,
              avoid: set[str] | None = None,
              reading: CopyReading | None = None,
              hint: str = "",
              used: set[str] | None = None) -> "PrefilterResult":
    """给一个素材片筛候选。

    unit 是这一段（`strategy` = 原片大类，硬模式的边界）；project 认不准直接返回空。
    """
    settings = config or PrefilterConfig()
    if settings.scope_mode not in SCOPE_MODES:
        raise ValueError(f"scope_mode 只能是 soft / hard，收到「{settings.scope_mode}」")
    if project is None:
        return PrefilterResult(mode="没认准项目，不能配镜")
    forced = _forced_result(unit, copy_text, profiles, style, project, settings,
                            avoid, reading, hint, used)
    if forced is not None:
        return forced
    prior = str(unit.strategy or "")
    scope = project.category_scope(prior) if prior else ()
    correction = correction_of(reading, prior, project) if reading is not None else ("", "")
    targets, intent_source = _targets_of(reading, correction, scope, project, settings)
    blocked = (blocked_categories(reading, copy_text, project)
               if settings.scope_mode == "soft" else set())

    pool, scored, mode = _pool_with_relax(
        unit, copy_text, profiles, style, project, settings, avoid or set(),
        targets, scope, correction, hint, intent_source, blocked=blocked)
    if not pool:
        return PrefilterResult(mode=f"「{project.id}」的素材库里没有能用的空镜")

    # 保底配额：硬模式沿用"纠错/子类提示/原片大类"的顺序；软模式不保原片大类的配额，
    # 否则清单头部又会被同一个大类占满，等于把硬边界从后门放回来。
    order = scope if settings.scope_mode == "hard" else ()
    ranked = rank_with_quota(stable_order(scored), _preferred(order, correction, hint),
                             settings.limit)
    ranked = _drop_used(ranked, used or set())
    return PrefilterResult(
        mode=mode, ranked=tuple(ranked), reference_score=round(best_reference(scored), 3),
        correction=correction, hint=hint)


def _forced_result(unit, copy_text, profiles, style, project, settings, avoid,
                   reading, hint, used):
    """文案强制换镜段：硬分类走硬过滤；体系卖点在指定两类里软选。非强制段返回 None。"""
    required = str(getattr(unit, "required_category", "") or "")
    if required:
        forced_unit = replace(unit, required_category="")
        result = prefilter(forced_unit, copy_text, profiles, style, project,
                           replace(settings, scope_mode="hard", strict_required=True),
                           avoid, None, hint, used)
        mode = (f"文案强制换镜→{required}（硬分类）" if result.ranked
                else f"文案强制换镜→{required}：这个分类里没有可用素材")
        if not result.ranked and avoid:
            # 强制分类只剩"别的片子用过"的素材：宁可复用也不能让这段配空。
            retry = prefilter(forced_unit, copy_text, profiles, style, project,
                              replace(settings, scope_mode="hard", strict_required=True),
                              None, None, hint, used)
            if retry.ranked:
                result = retry
                mode = f"文案强制换镜→{required}（这类新素材不够，允许跨片复用）"
        return replace(result, mode=mode)

    candidates = tuple(getattr(unit, "candidate_categories", ()) or ())
    if not candidates:
        return None
    allowed = {item.asset_id for item in project_pool(profiles, project.id)
               if item.group in set(candidates)}
    subset = [item for item in profiles if item.asset_id in allowed]
    result = prefilter(replace(unit, candidate_categories=()), copy_text, subset,
                       style, project, settings, avoid, reading, hint, used)
    names = "/".join(candidates)
    mode = (f"文案强制换镜→{names}（这两类里软选）" if result.ranked
            else f"文案强制换镜→{names}：这两类里没有可用素材")
    return replace(result, mode=mode)


def _targets_of(reading, correction: tuple[str, str], scope: tuple[str, ...],
                project: Project, settings: PrefilterConfig
                ) -> tuple[tuple[str, ...], str]:
    """这一次"要什么类"：软边界走意图层，硬边界还是纠错/原片大类。"""
    if settings.scope_mode == "soft":
        return intent_targets(reading, correction, scope, project)
    corrected = project.category_scope(correction[0]) if correction[0] else ()
    return (corrected or scope), ""


def _drop_used(ranked: list["RankedCandidate"],
               used: set[str]) -> list["RankedCandidate"]:
    """本片用过的排掉；排完还有富余才换（不能因为去重把候选砍没）。"""
    fresh = exclude_used([item.profile for item in ranked], used)[0]
    if not fresh or len(fresh) >= len(ranked):
        return ranked
    keep = {item.asset_id for item in fresh}
    return [item for item in ranked if item.profile.asset_id in keep]



def exclude_used(candidates: list[MaterialProfile], used: set[str]
                 ) -> tuple[list[MaterialProfile], list[MaterialProfile]]:
    """按"这条片子已经用掉"拆成 (还没用过, 已用过)；保持原顺序。"""
    fresh = [item for item in candidates if item.asset_id not in used]
    return fresh, [item for item in candidates if item.asset_id in used]


def _preferred(order: tuple[str, ...], correction: tuple[str, str],
               hint: str) -> list[str]:
    """排序时要保底的分类：先纠错目标，再子类提示，最后 `order`（硬模式是原片大类）。"""
    out: list[str] = []
    if correction[0]:
        out.append(correction[0])
    if hint:
        out.append(hint)
    out.extend(order)
    unique: list[str] = []
    for name in out:
        if name and name not in unique:
            unique.append(name)
    return unique


def _pool_with_relax(unit, copy_text: str, profiles: list[MaterialProfile],
                     style: StyleProfile, project: Project, settings: PrefilterConfig,
                     avoided: set[str], targets, scope: tuple[str, ...],
                     correction: tuple[str, str], hint: str,
                     intent_source: str = "", blocked: set[str] | None = None
                     ) -> tuple[list[MaterialProfile], list["RankedCandidate"], str]:
    """按口径出候选池：软边界=全项目，硬边界=目标 scope（库不够才放宽）。

    跨片去重（avoid）是"优先避开别的片子用过的素材"：如果避完连最小候选池都不够，
    就放开 avoid，宁可复用也不能让这一段配不出素材。
    `blocked` 是"这段文案不该用的分类"（讲效果时挡老师出镜类），挡完一条不剩就不挡。
    """
    blocked = blocked or set()
    reuse_relaxed = False
    base = project_pool(profiles, project.id, avoided)
    safe = _without_blocked(
        [item for item in base if category_allowed(item.group, copy_text, unit.scene)],
        blocked)
    # 软边界没有硬分类兜底：避完太少就放开 avoid，免得整段没候选。
    # 硬边界交给 _hard_pool 自己放宽（它会写"库不够"模式，老契约不能丢）。
    if settings.scope_mode == "soft" and avoided and len(safe) < settings.min_pool_after_avoid:
        reuse_relaxed = True
        base = project_pool(profiles, project.id)
        safe = _without_blocked(
            [item for item in base if category_allowed(item.group, copy_text, unit.scene)],
            blocked)
    # 目标分类被别的片子用光了（比如所有「对着手机练习」都上过片）：只把这一类放开，
    # 别让"在家对着手机练"的文案被迫配成别的大类。其它大类照旧避开。
    if settings.scope_mode == "soft" and targets:
        wanted = set(targets)
        fresh_targets = [item for item in safe if item.group in wanted]
        if len(fresh_targets) < settings.min_pool_after_avoid:
            wide = [item for item in project_pool(profiles, project.id)
                    if item.group in wanted
                    and category_allowed(item.group, copy_text, unit.scene)]
            extra = [item for item in wide if item not in safe]
            if extra:
                safe = safe + extra
                reuse_relaxed = True

    if settings.scope_mode == "soft":
        mode = soft_mode_text(intent_source, tuple(targets), correction)
        if reuse_relaxed:
            mode += "·可用新素材不足，已放开跨片复用"
        scored = [score_candidate(unit, copy_text, item, style, project, settings,
                                  targets, hint)
                  for item in safe]
        return safe, scored, mode

    chosen, mode = _hard_pool(unit, copy_text, profiles, project, settings, avoided,
                              safe, targets, scope, correction)
    scored = [score_candidate(unit, copy_text, item, style, project, settings,
                              targets, hint)
              for item in chosen]
    return chosen, scored, mode


def _hard_pool(unit, copy_text: str, profiles: list[MaterialProfile], project: Project,
               settings: PrefilterConfig, avoided: set[str], safe: list[MaterialProfile],
               targets, scope: tuple[str, ...], correction: tuple[str, str]
               ) -> tuple[list[MaterialProfile], str]:
    """硬边界：原片大类 scope 内优先；库里没有才按同大类族 / 全项目兜底。"""
    wanted = set(targets)
    primary = [item for item in safe if item.group in wanted]
    relaxed = False
    if avoided and len(primary) < settings.min_pool_after_avoid:
        wide = [item for item in project_pool(profiles, project.id)
                if item.group in wanted
                and category_allowed(item.group, copy_text, unit.scene)]
        if len(wide) > len(primary):
            primary, relaxed = wide, True

    widened = False
    if correction[0] and len(primary) < settings.min_pool_after_avoid:
        # 纠错目标素材不够，才允许回原片 scope 凑；mode 会写明，不能悄悄回原片
        extra = [item for item in safe if item.group in scope and item not in primary]
        if extra:
            primary, widened = primary + extra, True

    if not primary:
        if settings.strict_required:
            return [], "文案强制换镜：这个分类里没有可用素材"
        return family_or_safe(safe, project, wanted, correction)
    mode = hard_mode_text(scope, correction, primary=True, relaxed=relaxed,
                          widened=widened)
    return primary, mode


def _without_blocked(items: list[MaterialProfile], blocked: set[str]
                     ) -> list[MaterialProfile]:
    """挡掉这段文案不该用的分类；挡完一条不剩就放弃遮挡（宁可用也不留空）。"""
    if not blocked:
        return items
    kept = [item for item in items if not _is_blocked_group(item.group, blocked)]
    return kept or items


def _is_blocked_group(group: str, blocked: set[str]) -> bool:
    """分类路径命中被挡的大类（含它的子分类）。"""
    return any(group == name or group.startswith(f"{name}/") for name in blocked)


def project_pool(profiles: list[MaterialProfile], project_id: str,
                 avoid: set[str] | None = None) -> list[MaterialProfile]:
    """这个项目里能当空镜的素材。同内容的多份（两个项目各放一份）只留一条。"""
    avoided = avoid or set()
    seen: set[str] = set()
    pool: list[MaterialProfile] = []
    for profile in profiles:
        if profile.project != project_id or not profile.group:
            continue
        if profile.frames < MIN_PIECE_FRAMES:
            continue
        key = profile.content_hash or profile.asset_id
        if key in avoided or key in seen:
            continue
        seen.add(key)
        pool.append(profile)
    return pool


@dataclass(frozen=True)
class PrefilterResult:
    """预筛结果。mode 说明走的是原片大类、同大类族、文案兜底还是软边界。"""

    mode: str
    ranked: tuple[RankedCandidate, ...] = ()
    reference_score: float = 0.0
    #: 文案纠错目标（"" = 没改）。
    correction: tuple[str, str] = ("", "")
    #: 模型判定的子类路径（"" = 没判/不确定）。
    hint: str = ""

    @property
    def candidates(self) -> list[MaterialProfile]:
        return [item.profile for item in self.ranked]
