"""配镜相似度的纯文字计算：字面重合、分类关系、素材描述拼装。

为什么单独拆出来（AGENTS §2.2/§2.3）：硬边界（2026-11-08 口径）和软边界（3.4 口径）
用的是同一套"像不像"的计算，混在 `retrieval.py` 里那个文件就贴 400 行红线了；
而且这里只算分，不决定候选池、不碰文件，正好一个文件一个理由。

纯函数：不读时间轴、不碰素材文件、不调模型。
"""

from .materials import MaterialProfile
from .project import Project, parent_of
from .retrieval_family import same_family

#: 跑步/跳广场舞是专用画面，不是通用空镜：文案或原片画面提到跑步/户外才允许配。
#: 2026-11-08 用户报的"原片写着户外走路却配了老师动作"，就是没认原片画面。
RUNNING_CATEGORIES = ("跑步 跳广场舞", "跑步", "跳广场舞", "跑步 跳操 广场舞", "户外运动")
#: 否定句也要认（"不是靠跑多少公里"），所以词表偏宽，命中一个就算。
RUNNING_WORDS = ("跑步", "广场舞", "跳操", "跳舞", "跑起来", "跑多少", "公里",
                 "跳多久", "操", "户外", "跑", "km", "千米")


def text_overlap(first: str, second: str) -> float:
    """按两个字的组合算重合度（0~1）。中文短句用这个够用，而且免费、可解释。"""
    left, right = _bigrams(first), _bigrams(second)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def contains(needle: str, haystack: str) -> float:
    """needle 有多大一部分出现在 haystack 里（0~1）。"""
    left, right = _bigrams(needle), _bigrams(haystack)
    if not left:
        return 0.0
    return len(left & right) / len(left)


def strategy_similarity(reference: str, candidate: str,
                        project: Project | None = None) -> float:
    """两个分类有多像：完全相同 1.0；同一父级的兄弟子类 0.9；同一大类族 0.3。"""
    if not reference or not candidate:
        return 0.0
    if reference == candidate:
        return 1.0
    if "/" in reference or "/" in candidate:
        if parent_of(reference) == parent_of(candidate):
            return 0.9
    return 0.3 if same_family(parent_of(reference), parent_of(candidate), project) else 0.0


def reference_score(unit, profile: MaterialProfile, project: Project) -> float:
    """跟原片这一镜像不像：分类 > 画面描述 > 同类大类。量化打分也用它。"""
    strategy = strategy_similarity(unit.strategy, profile.group, project)
    scene = text_overlap(unit.scene, material_text(profile, project))
    category = category_affinity(unit.strategy, profile, project)
    return 0.55 * strategy + 0.25 * scene + 0.20 * category


def copy_score(unit, copy_text: str, profile: MaterialProfile) -> float:
    """跟这段文案合不合：素材的意图标签能不能接上这段话。量化打分也用它。"""
    intents = "、".join(profile.intents)
    from_copy = max((contains(word, copy_text) for word in profile.intents), default=0.0)
    tags = text_overlap(copy_text, "、".join(profile.tags) + profile.summary)
    from_reference = text_overlap("、".join(unit.intents) + unit.text,
                                  intents + profile.summary)
    return 0.5 * from_copy + 0.25 * tags + 0.25 * from_reference


def style_affinity(profile: MaterialProfile, style) -> float:
    """这条片子的剪辑人爱不爱用这个分类（按他最常用的那类归一化）。"""
    share = style.strategy_share
    if not share:
        return 0.0
    top = max(share.values())
    if not top:
        return 0.0
    weight = style.weight_of(profile.group) or style.weight_of(parent_of(profile.group))
    return round(weight / top, 3)


def material_text(profile: MaterialProfile, project: Project) -> str:
    """素材的画面对比文字：AI 看到的画面属性 + 用户写的分类说明（用户说明更稳）。"""
    parts = [profile.summary, "、".join(profile.tags), profile.action,
             profile.people, profile.roles, profile.scene_scale, profile.setting,
             profile.shot_notes, project.note_of(profile.group)]
    return "、".join(part for part in parts if part)


def category_affinity(strategy: str, profile: MaterialProfile, project: Project) -> float:
    """原片这一镜的分类和素材分类对得上就加分；同大类的子类给一点。"""
    if not strategy or not profile.group:
        return 0.0
    if profile.group == strategy:
        return 1.0
    if parent_of(profile.group) == parent_of(strategy) and "/" in profile.group:
        return 0.9
    if same_family(parent_of(strategy), parent_of(profile.group), project):
        return 0.3
    return 0.0


def category_allowed(category: str, copy_text: str, scene_text: str = "") -> bool:
    """跑步/跳广场舞是专用画面：文案或**原片画面描述**提到跑步/户外才允许配。

    只看文案不够：像「不是靠跑多少公里」这种否定句、或者文案没提但原片就是户外跑步，
    都要认原片画面。软边界也一样守这条 —— 它是安全阀，不是分类先验。
    """
    if category not in RUNNING_CATEGORIES:
        return True
    text = f"{copy_text or ''} {scene_text or ''}"
    return any(word in text for word in RUNNING_WORDS)


def _bigrams(text: str) -> set[str]:
    clean = "".join(ch for ch in str(text or "") if ch.strip())
    return {clean[index:index + 2] for index in range(len(clean) - 1)} or {clean}
