"""配镜：一段素材片只挑**一条**素材，入点在素材里随机（写进计划，重渲染不变）。

2026-11-14 口径（`docs/plans/PRECISION_PLAN_2026-11-14.md` §D）：
  · 配镜单位 = 素材片（`beats` 在空镜块内按句子切出来的一段，1~3 句、2~4 秒）；
  · 一段一条素材，不再"按素材整长首尾相接铺满"；
  · 入点不从第 0 帧开始：在 `[4 秒, 素材长 - 本条时长]` 里随机（seed = 片子 + 段起点），
    素材不够长（放不下 4 秒头部）就从 0 开始 —— 配镜不主动循环；
  · 挑哪条素材由外面注入（MaterialChooser），候选怎么筛在 `retrieval.py`。

同一条片子内不重复用素材；挑哪条**优先模型第 1 名**，第 1 名用过再按名单顺序取下一个
未用的（2026-11-20 用户验收口径：准确优先，不再在前几名里随机）。
"""

import random
import zlib
from dataclasses import dataclass
from typing import Protocol

from ..render.models import MAX_LOOP_TIMES, loop_times
from ..timeline.timecode import parse_fps
from ..timeline.validator import ValidationConfig
from .materials import MaterialProfile
from .project import Project
from .style import StyleProfile

# 一小段最短多少帧。跟校验器用同一条线 —— 比它短的话成片会被校验拦下来。
MIN_PIECE_FRAMES = ValidationConfig().min_broll_frames

# 一次让模型挑几个；真正只在**第 1 名**落选（本片用过）时按名单顺序往后取。
MAX_PICKS = 6

#: 模型名单里取的范围：只认第 1 名；第 1 名用过才按名单顺序取下一个未用的。
#: 2026-11-20 用户验收：模型 top1 更对，实际却随机到第 2/3 名 → 改成准确优先。
TOP_CHOICES = 1

#: 入点避开素材头部这么多秒（用户要求别每次都从素材前几秒开始）。
HEAD_SEC = 4.0

#: 配镜规则版本。规则一变就 +1 —— 计划缓存靠它失效（见 match_cache_key）。
#: 2026-11-20 +1：选材从"Top3 随机"改成"优先模型第 1 名，用过再按名单顺序取下一个"。
#: 2026-11-22 +1（3.4）：候选池默认改软边界（意图定类 + 画面描述排序），旧计划缓存必须失效。
#: 2026-11-23 +1（4→5）：新增"文案强制换镜"（助教/体系卖点），强制段分类是硬过滤。
#: 2026-11-26 +1（5→6）：讲效果/体态的文案不再把老师出镜类放进候选（用户验收口径）。
#: 2026-11-26 +1（6→7）：目标分类被别的片子用光时只放开这一类，别让手机跟练文案被迫配素人。
MATCH_RULE_VERSION = "7"

#: 配镜结果里几句给人看的说明。编排层和这里共用一份，别各写各的。
NOTE_NO_CANDIDATES = "这个项目的素材库里没有能用的空镜素材"
NOTE_NO_SCRIPT = "这段画面里没读到文案，挑不出该配什么"
NOTE_PICK_FALLBACK = "模型没挑出来，按预筛排序兜底"
NOTE_REUSE = "这条片子的素材不够用，复用了一条"


def guide_for(project: Project, style: StyleProfile, reference: str = "",
              mode: str = "", reading=None, source_category: str = "",
              correction: tuple[str, str] = ("", ""), hint: str = "",
              required_category: str = "",
              candidate_categories: tuple[str, ...] = ()) -> str:
    """给模型的一段指导：这条片子是哪个项目、这一段原片属于哪个大类、文案在说什么。

    两套口径都从这里出（软/硬边界从 `mode` 里认：调用方把 prefilter 的 mode 原样传进来，
    不再要求它多传参数，接口窄一点、少一个漏改的地方）：

    - hard（2026-11-08 方案 §3.3）：**原片大类是硬边界**，候选池已经只留这个大类
      （含子分类）；文案只用来在同一大类里挑更贴的画面，只有白名单纠错才提另一个大类。
    - soft（3.4，2026-11-22）：意图层定目标大类，检索层用**原片画面描述**挑最像的；
      分类命中只是加分项，允许跨大类 —— 指导语必须跟着改，不然模型被两套说法撕着。
    """
    soft = str(mode).startswith("软边界")
    teacher = "、".join(project.teacher_names) or "不限"
    parts = [f"这条片子属于「{project.id}」项目（老师 {teacher}）。"]
    if source_category:
        parts.append(_source_note(source_category, soft))
    if required_category:
        parts.append(f"**文案强制换镜**：这一段按文案必须配「{required_category}」类；"
                     f"候选池已经只剩这个类，不要挑别的。")
    elif candidate_categories:
        names = "」/「".join(candidate_categories)
        parts.append(f"**文案强制换镜**：这一段按文案必须是「{names}」这两类之一；"
                     f"候选池已经只剩这两类，不要挑别的。")
    if reading is not None:
        parts.append(reading_note(reading, intent_first=soft))
    if hint:
        parts.append(f"**文案更像**：{hint}（模型判断，可参考；不是硬规则）。")
    if style.units:
        parts.append(f"**这个剪辑人的空镜思路**：{style.brief()}")
    parts.append("分类对照：\n" + "\n".join(
        f"· {name} → {note or '（没有说明）'}" for name, note in
        ((category.name, category.note) for category in project.categories)))
    if reference:
        parts.append(_reference_note(reference, soft))
    parts.append(_closing_note(correction, soft))
    return "\n".join(parts)


def _source_note(source_category: str, soft: bool) -> str:
    """原片大类在指导语里的定位：硬边界是"只能在这挑"，软边界只是定类参考。"""
    if soft:
        return (f"**这一段原片画面属于**：{source_category}（剪辑师定的定性，"
                "只作定类参考；候选已按画面描述排过序，分类命中只是加分项，"
                "可以跨大类挑更贴的画面）。")
    return (f"**这一段原片画面属于**：{source_category}"
            "（剪辑师定的定性；候选池只在这个大类里，含它的子分类）。**不要跨大类挑**。")


def _reference_note(reference: str, soft: bool) -> str:
    """原片画面描述：软边界下它就是检索的主依据，要跟硬边界的老说法区分开。"""
    if soft:
        return f"**这一段原片画面描述（找素材的主要依据）**：{reference}"
    return f"**这一段原片配的画面是**：{reference}"


def _closing_note(correction: tuple[str, str], soft: bool) -> str:
    """最后一句：纠错目标怎么说、没有纠错时软/硬两种口径分别怎么收尾。"""
    if correction[0]:
        return (f"**文案纠错**：{correction[1]}。如果素材库里确实有「{correction[0]}」"
                "这类画面，它也可以进候选；没有就仍在原片大类里挑。")
    if soft:
        return ("文案意图用来定目标大类，画面像不像才是主排序 —— "
                "画面明显更像别的大类时，可以跨大类挑。")
    return "文案只用来在同一个大类里挑更贴的画面 —— 别因为文案换到别的大类。"


def reading_note(reading, intent_first: bool = False) -> str:
    """把"文案理解"写成给模型看的一段。

    hard：只做参考，不覆盖原片大类（2026-11-08 口径）。
    soft：它就是"意图层"，决定目标大类（2026-11-22 口径）。
    """
    categories = " → ".join(reading.categories) or "（没推荐具体分类）"
    grid_hint = ("\n- 这段在列举多个动作/体式：**多宫格/汇总类画面优先**，"
                 "哪怕画面里不是老师本人，也比单条演示更贴。" if reading.intent == "动作汇总" else "")
    head = ("**这一段文案的意图（决定目标大类）**" if intent_first
            else "**这一段文案在说什么（只做参考）**")
    tail = ("定类以后，同一目标大类里优先挑画面像的；画面明显更像别的大类时也可以跨。"
            if intent_first else
            "同大类内挑画面时可以用：说老师本人就别配助教/学员/素人；说用户就配素人/居家；"
            "在列举多个动作/体式时优先多宫格。")
    return (f"{head}：说的是「{reading.subject}」，"
            f"在讲「{reading.intent}」。文案倾向的分类（按优先级）：{categories}。"
            f"理由：{reading.reason or '（模型没给理由）'}。\n"
            f"{tail}{grid_hint}")


@dataclass(frozen=True)
class Pick:
    """模型挑中的一个素材：id + 它给的理由（理由要留着，人要能看懂为什么）。"""

    asset_id: str
    why: str = ""


@dataclass(frozen=True)
class Piece:
    """一段素材片：用哪段素材、盖哪几帧（半开区间）、从素材第几帧开始放。"""

    start_frame: int
    end_frame: int
    asset_id: str
    src_in_frame: int = 0

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class SegmentMatch:
    """一个素材片的配镜结果（一段 == 一条素材）。"""

    start_frame: int
    end_frame: int
    script_text: str
    picks: tuple[Pick, ...] = ()
    pieces: tuple[Piece, ...] = ()
    note: str = ""
    mode: str = ""
    reference_score: float = 0.0
    strategy: str = ""
    #: 文案纠错目标（"" = 没改）。给人看"为什么这段换了另一个大类"。
    correction: tuple[str, str] = ()

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame

    @property
    def covered(self) -> int:
        """配上的帧数。比区间短就说明没配满。"""
        return sum(piece.frame_count for piece in self.pieces)

    def to_dict(self) -> dict:
        return {
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "script_text": self.script_text,
            "note": self.note,
            "mode": self.mode,
            "reference_score": self.reference_score,
            "strategy": self.strategy,
            "picks": [{"asset_id": item.asset_id, "why": item.why} for item in self.picks],
            "pieces": [{"start_frame": item.start_frame, "end_frame": item.end_frame,
                        "asset_id": item.asset_id, "src_in_frame": item.src_in_frame}
                       for item in self.pieces],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SegmentMatch":
        """从 matching_report.json 读回来。打分脚本要评旧报告，不能让数据格式各写一份。"""
        return cls(
            start_frame=int(data["start_frame"]),
            end_frame=int(data["end_frame"]),
            script_text=str(data.get("script_text", "")),
            picks=tuple(Pick(asset_id=str(item["asset_id"]), why=str(item.get("why", "")))
                        for item in data.get("picks") or []),
            pieces=tuple(Piece(start_frame=int(item["start_frame"]),
                               end_frame=int(item["end_frame"]),
                               asset_id=str(item["asset_id"]),
                               src_in_frame=int(item.get("src_in_frame", 0)))
                         for item in data.get("pieces") or []),
            note=str(data.get("note", "")),
            mode=str(data.get("mode", "")),
            reference_score=float(data.get("reference_score", 0)),
            strategy=str(data.get("strategy", "")),
        )


class MaterialChooser(Protocol):
    """挑素材：给一段文案、候选、这条片子已用过哪些、以及指导语，
    回按合适度排序的名单（最合适的排第一）。"""

    def __call__(self, script_text: str, candidates: list[MaterialProfile],
                 wanted: int, used: dict[str, int], hint: str = "") -> list[Pick]: ...


def loopable(needed_frames: int, available_frames: int) -> bool:
    """盖这么多帧会不会循环太多次。渲染器超了会直接拦住，所以写回前就得先挡住。"""
    if available_frames <= 0:
        return False
    return loop_times(needed_frames, available_frames) <= MAX_LOOP_TIMES


def seed_for(film: str, start_frame: int) -> int:
    """一段的随机种子：同一条片子同一个段起点永远得到同一个入点（重渲染不变）。"""
    return zlib.crc32(f"{film}|{int(start_frame)}".encode("utf-8"))


def pick_index(count: int, seed: int) -> int:
    """在 `count` 个候选里按种子挑一个下标（同一段每次跑都挑同一条）。

    TOP_CHOICES=1 后实际只剩"取第 0 个"这一条路径；保留函数是为了单测和以后
    万一要放开"在 N 个里挑"时不用再改调用方。
    """
    if count <= 1:
        return 0
    return random.Random(seed).randrange(count)


def in_point(material: MaterialProfile, piece_sec: float, seed: int,
             fps: float = 30.0) -> int:
    """素材内部入点：在 [4 秒, 素材长-本条时长] 里按种子随机。

    素材不够长（放不下 4 秒头部）就退回 0 —— 配镜不主动循环，循环是渲染端的兜底。
    """
    material_fps = float(parse_fps(material.fps or "30"))
    if material_fps <= 0 or fps <= 0:
        return 0
    material_sec = material.frames / material_fps
    latest_sec = material_sec - piece_sec
    if latest_sec < HEAD_SEC:
        return 0
    low = int(round(HEAD_SEC * material_fps))
    high = int(round(latest_sec * material_fps))
    if high <= low:
        return max(0, min(low, material.frames - 1))
    return random.Random(seed).randrange(low, high + 1)


def single_piece(start_frame: int, end_frame: int, material: MaterialProfile,
                 seed: int, fps: float = 30.0) -> Piece:
    """一段素材片 → 一条 Piece（不入循环、不铺第二段）。"""
    frames = int(end_frame) - int(start_frame)
    piece_sec = frames / fps if fps > 0 else 0.0
    return Piece(start_frame=int(start_frame), end_frame=int(end_frame),
                 asset_id=material.asset_id,
                 src_in_frame=in_point(material, piece_sec, seed, fps))


def match_segment(start_frame: int, end_frame: int, script_text: str,
                  candidates: list[MaterialProfile], chooser: MaterialChooser,
                  used: dict[str, int] | None = None, reference: str = "",
                  guide: str = "", mode: str = "", reference_score: float = 0.0,
                  strategy: str = "", seed: int = 0, fps: float = 30.0) -> SegmentMatch:
    """给一段素材片配镜：候选 → 问模型排序 → 取模型第 1 名（用过才往后取）。

    串行入口，主要给测试和单段重配用；批量编排在 `matching.py`。
    """
    if not candidates:
        return SegmentMatch(start_frame, end_frame, script_text, mode=mode,
                            strategy=strategy, reference_score=reference_score,
                            note=NOTE_NO_CANDIDATES)
    if not script_text.strip():
        return SegmentMatch(start_frame, end_frame, script_text, mode=mode,
                            strategy=strategy, reference_score=reference_score,
                            note=NOTE_NO_SCRIPT)

    picks = chooser(script_text, candidates, MAX_PICKS, used or {}, guide)
    chosen, note = pick_one(picks, candidates, used or {}, seed)
    if chosen is None:
        return SegmentMatch(start_frame, end_frame, script_text, picks=tuple(picks),
                            mode=mode, strategy=strategy,
                            reference_score=reference_score, note=NOTE_NO_CANDIDATES)
    if used is not None:
        used[chosen.asset_id] = used.get(chosen.asset_id, 0) + 1
    return SegmentMatch(start_frame, end_frame, script_text, picks=tuple(picks),
                        pieces=(single_piece(start_frame, end_frame, chosen, seed, fps),),
                        mode=mode, strategy=strategy, reference_score=reference_score,
                        note=note)


def pick_one(picks: list[Pick], candidates: list[MaterialProfile],
             used: dict[str, int], seed: int
             ) -> tuple[MaterialProfile | None, str]:
    """从模型名单落到**一条**素材：按名单顺序取第一个本片没用过的。

    模型名单是"从最合适到次合适"排好的：第 1 名可用就用第 1 名；第 1 名本片用过了
    才按名单顺序往后取。模型名单全用过 → 预筛顺序兜底；候选也全用过 → 复用用得最少
    的那条（说明里写原因）。seed 保留在签名里，入点仍按种子随机、重渲染不变。
    """
    by_id = {item.asset_id: item for item in candidates}
    valid = [by_id[pick.asset_id] for pick in picks if pick.asset_id in by_id]
    fresh = [item for item in valid if not used.get(item.asset_id)]
    if fresh:
        return fresh[pick_index(min(len(fresh), TOP_CHOICES), seed)], ""
    note = "" if valid else NOTE_PICK_FALLBACK
    spare = [item for item in candidates if not used.get(item.asset_id)]
    if spare:
        return spare[pick_index(min(len(spare), TOP_CHOICES), seed)], note
    # 这条片子的素材都用过了：挑用得最少的那条（宁可复用也不留原片画面）
    recycled = sorted(candidates, key=lambda item: (used.get(item.asset_id, 0),
                                                   item.asset_id))[:TOP_CHOICES]
    return recycled[pick_index(len(recycled), seed)], NOTE_REUSE
