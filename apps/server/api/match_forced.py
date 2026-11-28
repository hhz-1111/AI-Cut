"""文案强制换镜的装配：把 domain 的纯规则接到一条具体片子上。

为什么单独一个文件：`matching_pipeline.py` 已经贴着 400 行硬上限；这里只做
"读逐镜头 evidence → 跑规则 → 并回检测结果 → 贴硬分类 / 记提示"这几件装配活。
"""

from pathlib import Path

from ..domain.video.forced_brolls import (apply_forced, force_brolls,
                                          forced_warnings, mark_required)
from ..infra.video.classify_cache import verdicts_of


def forced_detection(state, ctx: dict, detection, script, project):
    """检测结果 → (并入强制段后的检测结果, 强制换镜结果)。没有强制段就原样返回。"""
    force = force_brolls(detection, script.captions, project,
                         evidence_of=_evidence_of(state, ctx["digest"]))
    if not force.spans:
        return detection, force
    return apply_forced(detection, force), force


def apply_required(units, force):
    """把强制段的硬分类贴到 unit 上（检索据此硬过滤）。"""
    if not force.spans:
        return units
    return mark_required(units, force.spans)


def add_warnings(plan: dict, force) -> None:
    notes = forced_warnings(force)
    if notes:
        plan["warnings"] = list(plan.get("warnings") or []) + list(notes)


def _evidence_of(state, digest: str):
    """逐镜头 evidence 查询：读 shot_classifications.json；读不到就走 scene 兜底。"""
    path = Path(state.config.library_dir).parent / "shot_classifications.json"
    cached = verdicts_of(path, digest) if digest else {}

    def lookup(shot):
        for (start, end), verdict in cached.items():
            if start <= shot.start_frame and shot.end_frame <= end:
                return verdict.kind, verdict.evidence or {}
        return None

    return lookup
