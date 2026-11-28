"""配镜 3.4 的软边界：意图定类 + 画面描述检索（分类命中只加分，不硬砍候选池）。

为什么要有这一层（而不是继续改 `retrieval.py` 里的硬边界）：
  · 2026-11-08 的口径是"原片大类就是标准答案，候选池只能在这个大类里"；
  · 2026-11-22 的离线金标（`.scratch/lead-verify/gold_eval.py`）实测：纯画面描述的检索
    top1 命中 43.5%，比纯文案高 8.7 个点 —— 原片是剪辑师剪好的，画面本身更像"找素材"的信号；
  · 但利益点/痛点/多宫格/老师出镜这些目标类，光看画面定不出来，得靠文案意图。
所以拆成两层：意图层定"要什么类"，检索层用原片画面描述定"这一类里挑哪条"。
两套口径都要能跑、能一键切回去（`PrefilterConfig.scope_mode`），混在一个函数里会越改越乱。

纯函数：不碰文件、不调模型、不读时间轴。
"""

from .materials import MaterialProfile
from .project import Project
from .retrieval_family import same_family
from .retrieval_text import contains, material_text


def intent_targets(reading, correction: tuple[str, str], scope: tuple[str, ...],
                   project: Project) -> tuple[tuple[str, ...], str]:
    """意图层：先看文案纠错，再看文案倾向分类，都没有才拿原片大类兜底。

    返回 `(目标分类 scope, 来源)`；来源是给人看的（"文案意图" / "原片兜底" / "文案纠错"），
    会写进 plan 的 mode，验收时能一眼看出这段是靠什么定的类。
    冲突时以意图为准（用户 2026-11-22 拍板：文案意图定类）。
    """
    if correction[0]:
        return tuple(project.category_scope(correction[0])), "文案纠错"
    if reading is not None:
        for name in getattr(reading, "categories", ()) or ():
            paths = tuple(project.category_scope(str(name)))
            if paths:
                return paths, "文案意图"
    return tuple(scope), "原片兜底"


def scene_description_score(unit, profile: MaterialProfile, project: Project) -> float:
    """原片画面描述能被这条素材的画面描述覆盖多少（0~1）。

    为什么不用 `text_overlap`（Jaccard）：素材描述里有 summary+tags+action+roles+setting
    一长串，原片画面描述通常只有一句，Jaccard 会被"素材描述更长"这件事稀释，
    长画像的素材天然吃亏。检索场景下原片描述是 query、素材是文档，所以用"query 覆盖率"。
    """
    scene = str(getattr(unit, "scene", "") or "")
    if not scene.strip():
        return 0.0
    return contains(scene, material_text(profile, project))


def soft_mode_text(source: str, targets: tuple[str, ...],
                   correction: tuple[str, str]) -> str:
    """软边界这一次是怎么定类的，写成人话（界面上直接显示，别写枚举码）。"""
    tail = "（候选全库按画面描述排序，分类只加分）"
    if correction[0]:
        return f"软边界·文案纠错→{correction[0]}{tail}"
    if not targets:
        return f"软边界·文案兜底{tail}"
    if source == "文案意图":
        return f"软边界·文案意图→{targets[0]}{tail}"
    return f"软边界·原片兜底→{targets[0]}{tail}"


def hard_mode_text(scope: tuple[str, ...], correction: tuple[str, str],
                   primary: bool, relaxed: bool = False,
                   widened: bool = False) -> str:
    """硬边界这次是怎么定类的（从 retrieval.py 搬过来，那边快 400 行了）。"""
    if not primary:
        return "文案兜底（库里没有同思路的）"
    if correction[0]:
        base = f"文案纠错→{correction[0]}（候选池以纠错目标为准）"
    elif len(scope) <= 1:
        base = "按原片思路"
    else:
        base = f"按原片思路（{scope[0]}，含 {len(scope) - 1} 个子分类）"
    if widened:
        base = f"{base}·纠错目标素材不够，允许回原片"
    return f"{base}·库不够，允许跨片复用" if relaxed else base


def family_or_safe(safe: list[MaterialProfile], project: Project, wanted: set[str],
                   correction: tuple[str, str]
                   ) -> tuple[list[MaterialProfile], str]:
    """目标大类一条素材都没有：先按同大类族，再退全项目（说清是哪一步兜的）。"""
    family = [item for item in safe
              if any(same_family(name, item.group, project) for name in wanted)]
    if family:
        return family, ("纠错目标没素材，按同大类族兜底" if correction[0]
                        else "原片大类库里没素材，按同大类族兜底")
    return safe, "文案兜底（库里没有同思路的）"


def stable_order(scored: list) -> list:
    """稳定排序：分数从高到低，同分按 asset_id —— 同一份输入永远同一个顺序。"""
    return sorted(scored, key=lambda item: (-item.score, item.profile.asset_id))
