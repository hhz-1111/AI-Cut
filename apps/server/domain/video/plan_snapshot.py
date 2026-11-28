"""最近方案快照（last_plans）的新鲜度检查：旧规则 / 超长段的快照不能再当当前方案用。

为什么需要：快照是"上次配好就一直留着"的兜底数据，规则改过之后它不会自动失效；
前端拿它当兜底读计划、apply-plan 拿它兜底套用，如果不过滤，新规则（单条 ≤4.5 秒、
切点/配镜规则版本）就被旧快照绕过去了。

判定口径（纯函数，不读磁盘）：
  · 计划里必须带 `segment_version` / `match_rule_version`（`FilmPlan.to_dict` 写入）；
  · 两个版本都必须等于当前版本；
  · 每条段的时长都不超过 `max_broll_sec`。
"""

from ..limits import BROLL_MAX_SEC

#: 计划里没写 fps 时按这个算（和其余模块的默认一致）。
DEFAULT_FPS = 30.0


def is_fresh(plan: dict, *, segment_version: str, match_rule_version: str,
             max_broll_sec: float = BROLL_MAX_SEC) -> bool:
    """这份快照能不能当"当前规则下配出来的方案"用。"""
    if not isinstance(plan, dict):
        return False
    if str(plan.get("segment_version", "")) != str(segment_version):
        return False
    if str(plan.get("match_rule_version", "")) != str(match_rule_version):
        return False
    return _segments_within_limit(plan, max_broll_sec)


def _segments_within_limit(plan: dict, max_broll_sec: float) -> bool:
    try:
        fps = float(plan.get("fps") or DEFAULT_FPS)
        limit = float(max_broll_sec)
    except (TypeError, ValueError):
        return False
    if fps <= 0 or limit <= 0:
        return False
    # 和 pieces 的取整同口径：上限帧数用 floor，135 帧 @29.97fps 其实已经 4.504 秒。
    max_frames = max(1, int(limit * fps))
    for segment in plan.get("segments") or []:
        start = int(segment.get("start_frame", 0))
        end = int(segment.get("end_frame", 0))
        if end - start > max_frames:
            return False
    return True
