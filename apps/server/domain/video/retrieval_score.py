"""候选打分与排序：hard（原片大类为主）和 soft（画面描述为主）两套权重。

为什么单独一个文件：`retrieval.py` 管"从哪出候选、哪些不能用"，
这里只管"一条候选得多少分、按什么顺序"；两件事拆开，retrieval 才守得住 400 行硬上限。
纯计算：不碰文件、不调模型。
"""

from dataclasses import dataclass

from .materials import MaterialProfile
from .project import Project
from .retrieval_soft import scene_description_score
from .retrieval_text import copy_score, reference_score, style_affinity, text_overlap
from .style import StyleProfile

#: 纠错目标分类先保底放几条进提示词（不然会被同大类的量大素材挤掉）。
CATEGORY_QUOTA = 6

#: hard 模式总分权重（见方案 §3.3）：原片大类最重，文案只做纠错/微调，子类是小加分。
PRIOR_WEIGHT = 0.40
REFERENCE_WEIGHT = 0.18
COPY_WEIGHT = 0.15
SUBCATEGORY_WEIGHT = 0.12
STYLE_WEIGHT = 0.15

#: soft 模式总分权重。依据：2026-11-22 离线金标实测画面描述是更强的检索信号
#: （纯画面 top1 43.5% vs 纯文案 34.8%），所以画面分给最大头；分类命中只加 0.20，
#: 让"画面很像但分类不同"的素材能排到前面。五项合计 1.0，方便和 hard 对照。
SOFT_CATEGORY_WEIGHT = 0.20
SOFT_SCENE_WEIGHT = 0.50
SOFT_COPY_WEIGHT = 0.15
SOFT_SUBCATEGORY_WEIGHT = 0.10
SOFT_STYLE_WEIGHT = 0.05


@dataclass(frozen=True)
class RankedCandidate:
    """一条候选 + 它为什么被排到这里（人看得懂）。"""

    profile: MaterialProfile
    score: float
    reference_score: float
    copy_score: float
    style_score: float
    #: 是否落在目标分类里（1.0/0.0）。hard 模式是"硬边界内"，soft 模式只是加分项。
    category_score: float = 0.0
    subcategory_score: float = 0.0
    #: 原片画面描述对这条素材的覆盖率（只有 soft 模式算）。
    scene_score: float = 0.0

    def why(self) -> str:
        bits = [f"分类 {'对上' if self.category_score >= 1 else '没对上'}",
                f"原片相似 {self.reference_score:.2f}",
                f"文案贴合 {self.copy_score:.2f}"]
        if self.scene_score > 0:
            bits.append(f"画面贴合 {self.scene_score:.2f}")
        if self.subcategory_score > 0:
            bits.append(f"子分类贴合 {self.subcategory_score:.2f}")
        if self.profile.group:
            bits.append(f"分类「{self.profile.group}」")
        return "｜".join(bits)


def score_candidate(unit, copy_text: str, profile: MaterialProfile,
                    style: StyleProfile, project: Project, settings,
                    targets, hint: str) -> RankedCandidate:
    """按当前口径（hard / soft）算一条候选的总分和分项。"""
    if settings.scope_mode == "soft":
        return soft_score(unit, copy_text, profile, style, project, settings, targets, hint)
    prior = 1.0 if profile.group in targets else 0.0
    reference = reference_score(unit, profile, project)
    copy = copy_score(unit, copy_text, profile)
    style_score = style_affinity(profile, style)
    subcategory = _subcategory_score(profile.group, hint, unit, copy_text)
    total = (settings.prior_weight * prior
             + settings.reference_weight * reference
             + settings.copy_weight * copy
             + settings.subcategory_weight * subcategory
             + settings.style_weight * style_score)
    return RankedCandidate(profile=profile, score=round(total, 3),
                           reference_score=round(reference, 3),
                           copy_score=round(copy, 3),
                           style_score=round(style_score, 3),
                           category_score=prior,
                           subcategory_score=round(subcategory, 3))


def soft_score(unit, copy_text: str, profile: MaterialProfile,
               style: StyleProfile, project: Project, settings,
               targets, hint: str) -> RankedCandidate:
    """软边界打分：画面描述最大头，分类命中只加分（所以跨大类也可能排第一）。"""
    category = 1.0 if profile.group in targets else 0.0
    scene = scene_description_score(unit, profile, project)
    copy = copy_score(unit, copy_text, profile)
    style_score = style_affinity(profile, style)
    subcategory = _subcategory_score(profile.group, hint, unit, copy_text)
    total = (settings.soft_category_weight * category
             + settings.soft_scene_weight * scene
             + settings.soft_copy_weight * copy
             + settings.soft_subcategory_weight * subcategory
             + settings.soft_style_weight * style_score)
    return RankedCandidate(
        profile=profile, score=round(total, 3),
        reference_score=round(reference_score(unit, profile, project), 3),
        copy_score=round(copy, 3), style_score=round(style_score, 3),
        category_score=category, subcategory_score=round(subcategory, 3),
        scene_score=round(scene, 3))


def rank_with_quota(scored: list[RankedCandidate], preferred: list[str],
                    limit: int) -> list[RankedCandidate]:
    """先给纠错目标/子类提示/原片大类留配额，再按分数补满。"""
    ordered: list[RankedCandidate] = []
    chosen: set[str] = set()
    for name in preferred:
        rows = [item for item in scored if item.profile.group == name][:CATEGORY_QUOTA]
        for item in rows:
            if item.profile.asset_id not in chosen:
                chosen.add(item.profile.asset_id)
                ordered.append(item)
    for item in scored:
        if len(ordered) >= limit:
            break
        if item.profile.asset_id not in chosen:
            chosen.add(item.profile.asset_id)
            ordered.append(item)
    return ordered[:limit]


def best_reference(scored: list[RankedCandidate]) -> float:
    return max((item.reference_score for item in scored), default=0.0)


def _subcategory_score(group: str, hint: str, unit, copy_text: str) -> float:
    """子类贴合：模型判定的子类命中 1.0；否则按子类名和这段话的字面重合兜底。"""
    if hint and group == hint:
        return 1.0
    if "/" not in group:
        return 0.0
    leaf = group.rsplit("/", 1)[-1]
    return text_overlap(leaf, f"{unit.text}{unit.scene}{copy_text}")
