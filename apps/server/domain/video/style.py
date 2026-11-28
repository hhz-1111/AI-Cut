"""学习一条原片的"空镜思路"：这个剪辑人爱用什么画面、节奏多快、怎么把文案变成画面。

用户 2026-10-17 点出的关键：
> 不同的剪辑对文案所对应的使用的空镜都是不同的。先学习原片的空镜思路，
> 再从素材库去挑选相似思路的空镜；没有相似的，再按对文案的理解去配。

所以"思路"不是一句评价，而是可数的东西：
  · 每条原片空镜对应素材库里的哪个分类（用户自己定的分类名）
  · 这些镜头平均多长、最短最长（节奏）
  · 这条片子适合配什么话（intents 汇总）

原片自己的空镜镜头就是答案（`workspace/broll_pairs.json`），标签由
`scripts/label_scenes.py` 让模型按同一套词打完并存进 `workspace/scene_labels.json`。

这里只做统计和文字总结，不碰模型、不读文件 —— 能量化、能测、能复现。
"""

from dataclasses import dataclass
from statistics import median



@dataclass(frozen=True)
class StyleUnit:
    """原片里的一个空镜镜头：它配的是哪句话、画面是什么、属于哪种思路。"""

    text: str = ""
    scene: str = ""
    strategy: str = ""
    intents: tuple[str, ...] = ()
    frames: int = 0
    start_frame: int = 0
    #: 这条素材片属于哪个原片空镜块（外边界一帧不动，块内才切）。
    #: 老调用不传，默认 0 —— 老计划/旧缓存的行为一个字都不变。
    block_start_frame: int = 0
    block_end_frame: int = 0
    #: 这条素材片压了几句（句数，不是上屏行数）。
    sentence_count: int = 0
    #: 文案强制换镜指定的分类（"" = 正常软配镜）。有值时检索走硬过滤，不许跨类。
    required_category: str = ""
    #: 文案强制换镜允许的多个分类（体系卖点：带学员/多宫格两类里软选）。
    candidate_categories: tuple[str, ...] = ()

    @property
    def end_frame(self) -> int:
        return self.start_frame + self.frames


@dataclass(frozen=True)
class StyleProfile:
    """一条片子的空镜思路。数字都在这里，brief() 把它翻成人话。"""

    film: str
    project: str = ""
    teacher: str = ""
    units: int = 0
    total_frames: int = 0
    strategy_counts: tuple[tuple[str, int], ...] = ()
    intent_counts: tuple[tuple[str, int], ...] = ()
    mean_shot_sec: float = 0.0
    median_shot_sec: float = 0.0
    min_shot_sec: float = 0.0
    max_shot_sec: float = 0.0

    @classmethod
    def from_units(cls, film: str, units: list[StyleUnit], *, project: str = "",
                   teacher: str = "", fps: float = 30.0) -> "StyleProfile":
        usable = [unit for unit in units if unit.frames > 0] or units
        lengths = [unit.frames / fps for unit in usable if unit.frames > 0]
        return cls(
            film=film,
            project=project,
            teacher=teacher,
            units=len(units),
            total_frames=sum(unit.frames for unit in units),
            strategy_counts=_counts(unit.strategy for unit in units),
            intent_counts=_counts(intent for unit in units for intent in unit.intents),
            mean_shot_sec=round(sum(lengths) / len(lengths), 2) if lengths else 0.0,
            median_shot_sec=round(median(lengths), 2) if lengths else 0.0,
            min_shot_sec=round(min(lengths), 2) if lengths else 0.0,
            max_shot_sec=round(max(lengths), 2) if lengths else 0.0,
        )

    @property
    def strategy_share(self) -> dict[str, float]:
        total = sum(count for _, count in self.strategy_counts) or 1
        return {name: count / total for name, count in self.strategy_counts}

    def weight_of(self, strategy: str) -> float:
        """这条片子的剪辑人有多爱用这种思路（0~1）。没出现过的就是 0。"""
        return self.strategy_share.get(strategy, 0.0)

    def preferred(self, count: int = 4) -> tuple[str, ...]:
        ordered = sorted(self.strategy_counts, key=lambda row: -row[1])
        return tuple(name for name, _ in ordered[:count] if name)

    def brief(self) -> str:
        """给模型看的一段话。只用算出来的事实，不编。"""
        if not self.units:
            return "（这条片子没有可参考的原片空镜）"
        parts = [f"这条片子一共 {self.units} 个原片空镜，平均 {self.mean_shot_sec:.1f} 秒一个"
                 f"（最短 {self.min_shot_sec:.1f} / 最长 {self.max_shot_sec:.1f} 秒）。"]
        top = "、".join(f"「{name}」{count} 次" for name, count in self.strategy_counts[:4])
        if top:
            parts.append(f"这个剪辑人最常用：{top}。")
        intents = "、".join(name for name, _ in self.intent_counts[:5])
        if intents:
            parts.append(f"这些画面主要在接的话是：{intents}。")
        return "".join(parts)

    def to_dict(self) -> dict:
        return {
            "film": self.film,
            "project": self.project,
            "teacher": self.teacher,
            "units": self.units,
            "total_frames": self.total_frames,
            "strategy_counts": [{"strategy": name, "count": count}
                                for name, count in self.strategy_counts],
            "intent_counts": [{"intent": name, "count": count}
                              for name, count in self.intent_counts],
            "mean_shot_sec": self.mean_shot_sec,
            "median_shot_sec": self.median_shot_sec,
            "min_shot_sec": self.min_shot_sec,
            "max_shot_sec": self.max_shot_sec,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StyleProfile":
        return cls(
            film=str(data["film"]),
            project=str(data.get("project", "")),
            teacher=str(data.get("teacher", "")),
            units=int(data.get("units", 0)),
            total_frames=int(data.get("total_frames", 0)),
            strategy_counts=tuple((str(row["strategy"]), int(row["count"]))
                                  for row in data.get("strategy_counts") or []),
            intent_counts=tuple((str(row["intent"]), int(row["count"]))
                                for row in data.get("intent_counts") or []),
            mean_shot_sec=float(data.get("mean_shot_sec", 0)),
            median_shot_sec=float(data.get("median_shot_sec", 0)),
            min_shot_sec=float(data.get("min_shot_sec", 0)),
            max_shot_sec=float(data.get("max_shot_sec", 0)),
        )


def style_distance(first: StyleProfile, second: StyleProfile) -> float:
    """两条片子的思路差多远（0 = 一模一样，1 = 用的思路完全不重合）。

    用来回答"不同的剪辑是不是真的不一样" —— 一样的文案在 v03/v05/v08 里
    配的画面不同，这个距离就该 > 0，而不是我们编出来的说法。
    """
    names = set(first.strategy_share) | set(second.strategy_share)
    if not names:
        return 0.0
    overlap = sum(min(first.weight_of(name), second.weight_of(name)) for name in names)
    return round(1.0 - overlap, 3)


def _counts(values) -> tuple[tuple[str, int], ...]:
    """数一数，按次数从多到少排；同一个值只算一次。"""
    seen: dict[str, int] = {}
    for value in values:
        if value:
            seen[value] = seen.get(value, 0) + 1
    return tuple(sorted(seen.items(), key=lambda row: -row[1]))


def known_strategy(name: str) -> str:
    """把模型答的分类名清干净。分类是用户自己定的，不再拿全局词表卡它。"""
    return str(name or "").strip()
