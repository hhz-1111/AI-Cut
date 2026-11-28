"""一条片子的配镜编排：预筛 → 并发问模型 → 每段只挑**一条**素材。

这条链把三块拼起来：
  · `retrieval.prefilter` —— 只从**这个项目**的库里按"原片思路像不像"筛出 20 条
  · `match.guide_for`      —— 把项目、剪辑风格、原片这一段的画面写成给模型的指导
  · `match.pick_one` / `single_piece` —— 模型 Top 6 → 前 3 名里按种子随机一条、随机入点

2026-11-14 口径：**一段素材片 = 一条素材**，不再按素材整长铺满；
同一条片子里素材不重复；模型只在选素材时用一次（候选只有 1 条时不问模型，省一次调用）。

"已用过哪些素材"跨段带下去，所以同一条素材在一条片子里只出现一次；
滚动窗口（同时 6 段在飞）保证并发时每段看到的仍是"提交前已落定"的真实已用表。

为什么分块并发：一条片子十几段，一段问模型要 8 秒多，串行就是一分钟以上。
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .copy_reading import CopyReading
from .match import (
    MAX_PICKS,
    NOTE_NO_CANDIDATES,
    NOTE_NO_SCRIPT,
    Pick,
    SegmentMatch,
    guide_for,
    pick_one,
    seed_for,
    single_piece,
)
from .materials import MaterialProfile
from .project import Project
from .retrieval import PrefilterConfig, PrefilterResult, prefilter
from .script import VideoScript
from .style import StyleProfile, StyleUnit

#: 同时问几段。平台限流由 `infra/video/vision.py` 的全局限流（6 路）兜底。
CHOOSE_WORKERS = 6


@dataclass(frozen=True)
class FilmMatch:
    """一条片子配完的结果 + 这条片子走"思路"还是"文案兜底"的次数。"""

    film: str
    project: str = ""
    matches: tuple[SegmentMatch, ...] = ()

    def to_list(self) -> list[dict]:
        return [item.to_dict() for item in self.matches]

    @classmethod
    def from_list(cls, film: str, project: str, items: list[dict]) -> "FilmMatch":
        """从 matching_report.json 读回来，给打分脚本用。"""
        return cls(film=film, project=project,
                   matches=tuple(SegmentMatch.from_dict(item) for item in items))

    @property
    def modes(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for match in self.matches:
            counts[match.mode] = counts.get(match.mode, 0) + 1
        return counts


@dataclass(frozen=True)
class _UnitPlan:
    """一段的预筛结果和给模型的指导语。并发问模型之前先把这些本地活干完。"""

    unit: StyleUnit
    text: str
    result: PrefilterResult
    guide: str
    hint: str = ""
    seed: int = 0


def match_film(film: str, units: list[StyleUnit], script: VideoScript,
               profiles: list[MaterialProfile], chooser, project: Project,
               style: StyleProfile,
               config: PrefilterConfig | None = None,
               avoid: set[str] | None = None,
               readings: list[CopyReading] | None = None,
               hints: dict[int, str] | None = None,
               on_unit=None, fps: float = 30.0, seed_key: str = "") -> FilmMatch:
    """一条片子从头配到尾。

    units 是**素材片**（`beats` 在空镜块内按句子切出来的，带原片画面描述和原片大类），
    script 提供每段覆盖到的文案，profiles 是这个项目库里全部素材的画像。
    reading 是"这段在说谁、说什么、该配哪类"（和 units 一一对应；没给就走老行为）。
    hints 是"这段更像哪个子类"（{起始帧: 子类路径}，模型判定，可空）。
    fps 是源片帧率：入点按秒换算到素材帧要用它。
    seed_key 是随机入点的种子前缀（生产传工程 id；不传就用 film），
    同一段起点永远得到同一个入点，写进计划后重渲染不变。
    """
    plans: list[_UnitPlan] = []
    for index, unit in enumerate(units):
        text = script.text_between(unit.start_frame, unit.end_frame)
        reading = readings[index] if readings and index < len(readings) else None
        hint = (hints or {}).get(unit.start_frame, "")
        plans.append(_plan_of(unit, text, profiles, style, project, config, avoid,
                              reading, hint, seed_key or film))
    matches = _match_all(plans, chooser, on_unit, fps)
    return FilmMatch(film=film, project=project.id, matches=tuple(matches))


def _plan_of(unit: StyleUnit, text: str, profiles: list[MaterialProfile],
             style: StyleProfile, project: Project, config: PrefilterConfig | None,
             avoid: set[str] | None, reading: CopyReading | None,
             hint: str, film: str) -> _UnitPlan:
    result = prefilter(unit, text, profiles, style, project, config, avoid,
                       reading=reading, hint=hint)
    guide = guide_for(project, style, unit.scene, result.mode, reading,
                      source_category=unit.strategy,
                      correction=result.correction, hint=hint,
                      required_category=getattr(unit, "required_category", ""),
                      candidate_categories=getattr(unit, "candidate_categories", ()))
    return _UnitPlan(unit=unit, text=text, result=result, guide=guide, hint=hint,
                     seed=seed_for(film, unit.start_frame))


def _match_all(plans: list[_UnitPlan], chooser,
               on_unit, fps: float) -> list[SegmentMatch]:
    """连续提交、按原顺序落结果（不再"等整组最慢的那段"）。

    同时最多 CHOOSE_WORKERS 段在飞：最早那段一回来就落结果、补下一段。
    每段用的仍是"提交时前面所有段已经落定"的已用素材快照 —— 和串行语义一致，
    同样的输入每次跑出来的结果相同（不会因为模型谁先答完而变）。
    """
    usage: dict[str, int] = {}
    matches: list[SegmentMatch | None] = [None] * len(plans)
    in_flight: dict[int, object] = {}
    next_index = 0
    finished = 0

    def submit_ready(pool) -> None:
        nonlocal next_index
        while next_index < len(plans) and len(in_flight) < CHOOSE_WORKERS:
            in_flight[next_index] = _submit(pool, chooser, plans[next_index],
                                            dict(usage))
            next_index += 1

    with ThreadPoolExecutor(max_workers=CHOOSE_WORKERS) as pool:
        submit_ready(pool)
        while in_flight:
            waiting = in_flight.get(finished)
            if waiting is not None:
                waiting.result()  # 只等"最早还没落定"的那段，别的段照样在跑
            while finished in in_flight:
                future = in_flight[finished]
                if future is not None and not future.done():
                    break
                picks = [] if future is None else future.result()
                matches[finished] = _to_match(plans[finished], picks, usage, fps)
                _notify(on_unit, finished + 1, len(plans))
                del in_flight[finished]
                finished += 1
            submit_ready(pool)
    return [match for match in matches if match is not None]


def _submit(pool, chooser, plan: _UnitPlan, snapshot: dict[str, int]):
    """本地就能判死的（没候选 / 没文案）不用问模型，留个空位。"""
    if not plan.result.candidates or not plan.text.strip():
        return None
    return pool.submit(chooser, plan.text, plan.result.candidates, MAX_PICKS,
                       dict(snapshot), plan.guide)


def _to_match(plan: _UnitPlan, picks: list[Pick], usage: dict[str, int],
              fps: float) -> SegmentMatch:
    """把模型名单落到**一条**素材上，生成一段结果（字段跟 match_segment 一致）。"""
    if not plan.result.candidates:
        return _segment(plan, (), NOTE_NO_CANDIDATES)
    if not plan.text.strip():
        return _segment(plan, (), NOTE_NO_SCRIPT)

    chosen, note = pick_one(picks, plan.result.candidates, usage, plan.seed)
    if chosen is None:
        return _segment(plan, tuple(picks), NOTE_NO_CANDIDATES)
    usage[chosen.asset_id] = usage.get(chosen.asset_id, 0) + 1
    piece = single_piece(plan.unit.start_frame, plan.unit.end_frame, chosen,
                         plan.seed, fps)
    return _segment(plan, tuple(picks), note, pieces=(piece,))


def _segment(plan: _UnitPlan, picks: tuple[Pick, ...], note: str,
             pieces: tuple = ()) -> SegmentMatch:
    unit = plan.unit
    return SegmentMatch(unit.start_frame, unit.end_frame, plan.text, picks=picks,
                        pieces=pieces, note=note, mode=plan.result.mode,
                        strategy=unit.strategy,
                        reference_score=plan.result.reference_score,
                        correction=plan.result.correction)


def note_warnings(matches) -> tuple[str, ...]:
    """把"这一段没配到素材"的原因按段号汇总成给人看的 warning（同原因去重）。

    P3：匹配阶段已经算出 note（没文案/没候选素材），但计划段以前把它丢了；
    这里汇总进 plan.warnings，分析结果页能直接看到"第几段为什么没有空镜"。
    """
    grouped: dict[str, list[int]] = {}
    for index, match in enumerate(matches, start=1):
        note = str(getattr(match, "note", "") or "").strip()
        if note:
            grouped.setdefault(note, []).append(index)
    return tuple(f"第 {'、'.join(str(number) for number in numbers)} 段没配到素材：{note}"
                 for note, numbers in grouped.items())


def _notify(on_unit, done: int, total: int) -> None:
    if on_unit is not None:
        on_unit(done, total)

