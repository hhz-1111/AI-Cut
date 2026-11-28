"""替换段字幕怎么来：按模式保留现有行 / 重建，缺的从源片文案生成；样式按行量。

为什么单独一个文件：apply-plan 和 broll-intervals 都要这套逻辑，
但找文案、合并字幕这些细节写两遍迟早走样（一处补了空档、另一处没补）。
决策在 `domain.video.subtitle_plan.subtitle_work`（纯函数），这里只接脚本/落盘字段。

样式规则（2026-10-26 定）：
  · 工程没有 `subtitles.style` → 从源片逐行量，写主样式 + 逐行覆盖；
  · `style_source.kind == "manual"` → 用户手动调过，绝不覆盖；
  · 旧工程有 style 但 `style_source` 为空 → apply/regenerate 时强制重测替换（给提醒）；
  · 量不准（花字/像背景）就整份不写，退回全局 `config/style.json`。
"""

from pathlib import Path

from ..domain.render.assets import AssetNotFound
from ..domain.timeline.fps_convert import (
    project_fps_of,
    scale_ranges,
    script_at_fps,
    source_fps_of,
)
from ..domain.subtitle import SubtitleStyleSpec
from ..domain.subtitle.provenance import (
    ORIGIN_GENERATED, carry_over_lines, outside_lines,
)
from ..domain.subtitle.style_probe import ProbeOptions, ProbeResult, probe_style
from ..domain.video.apply_plan import ranges_of
from ..domain.video.subtitle_follow import follow_lines
from ..domain.video.subtitle_plan import (
    MODE_CLAMP, MODE_FIXED, MODE_FOLLOW, MODE_REGENERATE, MODE_RETIME, merge_lines,
    retime_lines, subtitle_lines, subtitle_work, uncovered_ranges,
)
from ..infra.video.script_reader import cache_version as script_cache_version
from .apply_support import NO_SCRIPT_WARNING, script_of_source
#: 逐行量测最多抽几行；三行不够解字宽/字距，34 行约 6~7 秒可接受。
STYLE_SAMPLE_LIMIT = 40
#: 太短的字幕（1 个字）不足以判断字宽/字距。
STYLE_MIN_TEXT_CHARS = 2
#: 用户手动调过样式的来源标记。前端保存样式时写这个值。
MANUAL_STYLE = "manual"
#: 自动量测写出来的来源标记。
MEASURED_STYLE = "measured"


class SubtitleWorkError(ValueError):
    """显式重建/量样式做不了（没文案、没源片）。消息直接给人看。"""


def restored(snapshot: dict) -> dict:
    """撤销/重做回写的整份字幕快照：原样落盘，不按模式重算、不量样式。

    删除区间会把该段行从时间轴里删掉；撤销只回区间的话这些行没有数据源，
    永远回不来（用户 2026-11-22 实测的丢字 bug）。所以撤销栈要连字幕一起存。
    """
    lines = [dict(line) for line in (snapshot.get("lines") or [])
             if isinstance(line, dict)]
    return {**snapshot, "lines": lines,
            "enabled": bool(snapshot.get("enabled", bool(lines)))}


def subtitles_for(state, timeline, brolls: list[dict], mode: str,
                  old_ranges: list[tuple[int, int]] | None = None) -> tuple[dict, str]:
    """算出时间轴 `subtitles` 字段 + 提醒（多条用"；"连起来，接口只有一个位置）。

    old_ranges 是"改之前"的空镜区间。给了它（编辑器写回）就只丢"落在旧区间里、
    但这次没区间了"的行；本来就不在任何旧区间里的用户字幕原样保留（审计 BUG-2）。
    regenerate_changed 只重建跟旧区间不一样的部分；keep/retime/follow 也用它区分
    "用户删出来的缝"和"这次新盖住的画面"（审计 BUG-4）。
    clamp 只夹紧/平移/删被删段的行，不生成新行（P0 起编辑器写回固定用它）；
    follow 是字幕跟着空镜走（含补行）；fixed 是原样不动；空 brolls 时字幕自然清空。
    """
    subtitles = dict(timeline.subtitles or {})
    # 数字人成片的字幕是整轨的：拖空镜/加删区间不该夹它、也不该按源片文案重建；
    # 智能换空镜工程没有这个标记，仍然走下面的老逻辑，一个字节都不变。
    if timeline.is_digital_human:
        return subtitles, ""
    ranges = ranges_of(brolls)
    if mode == MODE_RETIME:
        return _retimed(state, timeline, subtitles, ranges, old_ranges)
    if mode == MODE_CLAMP:
        # 只夹紧/平移/删被删段，不读源片文案 → 不生成新行（P0-A，2026-11-28）
        return _followed(state, timeline, subtitles, ranges, old_ranges, fill=False)
    if mode == MODE_FOLLOW:
        return _followed(state, timeline, subtitles, ranges, old_ranges)
    if mode == MODE_FIXED:
        return dict(subtitles), ""

    need_style, replace_legacy = _style_decision(subtitles, mode)
    work = subtitle_work(mode, list(subtitles.get("lines") or []),
                         ranges, old_ranges)
    script = script_of_source(state, str(timeline.base.get("asset_id", ""))) \
        if (work.regenerate or need_style) else None

    if work.regenerate and script is None:
        subtitles.update({"enabled": bool(work.keep), "lines": work.keep})
        return subtitles, NO_SCRIPT_WARNING

    # 台词生成用工程帧的文案（源帧文案 → 工程帧）；量样式还要源帧样本，见 _probe
    lines = _composed_lines(work, script, timeline, subtitles, mode, ranges)
    messages: list[str] = []
    if need_style and script is not None:
        lines, messages = _with_measured_style(
            state, timeline, script, ranges, lines, subtitles, replace_legacy)
    subtitles.update({"enabled": bool(lines), "lines": lines})
    return subtitles, "；".join(messages)


def rebuild_timeline(state, timeline) -> tuple[dict, list[str]]:
    """显式重建：源片文案 → 当前空镜区间内的完整字幕轨（去重、逐行样式）。"""
    if timeline.is_digital_human:
        raise SubtitleWorkError(
            "数字人成片的字幕是按文案整轨生成的，不能按原片重建；改文字直接在字幕列表里改")
    script = _script_or_raise(state, timeline, "重建字幕")
    ranges = _ranges_of_timeline(timeline)
    subtitles = dict(timeline.subtitles or {})
    if not ranges:
        raise SubtitleWorkError("这条片子还没有空镜替换区间，重建不了字幕")
    old_lines = list(subtitles.get("lines") or [])
    lines = subtitle_lines(_generation_script(script, timeline), ranges, timeline.fps,
                           ORIGIN_GENERATED, _script_source(timeline, script))
    if not lines:
        raise SubtitleWorkError(
            "这几个空镜区间里没找到能用的字幕文案（源片文案可能没读到，先重新分析一次）")
    # 重建只换文字：同文同时间的旧行沿用旧 id + 动画/花字；区间外的手建/导入行不吞
    # （它们留数据、由可见性决定不烧；否则"重建一下，区间外的字幕就没了"）。
    lines = carry_over_lines(lines, old_lines)
    lines = outside_lines(lines, old_lines, ranges)
    lines, messages = _with_measured_style(
        state, timeline, script, ranges, lines, subtitles, replace_legacy=True)
    subtitles.update({"enabled": True, "lines": lines})
    return subtitles, messages


def measure_timeline_style(state, timeline) -> tuple[dict, list[str]]:
    """不换文字，只重新量样式 + 逐行覆盖（写回时间轴由 route 负责）。"""
    if timeline.is_digital_human:
        raise SubtitleWorkError(
            "数字人成片用的是默认竖屏字幕样式，不需要从原片量；要改样式在字幕面板里调")
    script = _script_or_raise(state, timeline, "量字幕样式")
    lines = list((timeline.subtitles or {}).get("lines") or [])
    if not lines:
        raise SubtitleWorkError("这条片子还没有字幕行，先重建字幕或分析生成")
    subtitles = dict(timeline.subtitles or {})
    ranges = _ranges_of_timeline(timeline)
    lines, messages = _with_measured_style(
        state, timeline, script, ranges, lines, subtitles, replace_legacy=True)
    subtitles.update({"enabled": bool(lines), "lines": lines})
    if not subtitles.get("style"):
        raise SubtitleWorkError("原片字幕像花字或没量准，这次没改样式")
    return subtitles, messages


def warm_style(state, timeline, brolls: list[dict],
               mode: str = MODE_REGENERATE) -> bool:
    """后台预热：按 apply 同一套规则先量一次原片字幕样式，只填缓存不产出。

    选样本走 `_pick_samples`、缓存键走 `_measure_style`（和 style_warm 共用同一份），
    跟用户点进编辑器时 apply 用的是同一份 —— 这样预热完 apply 直接命中，11 秒量测
    就不在关键路径上了（根因见 docs/plans/EDITOR_INITIAL_APPLY_2026-11-19.md §5~§6）。
    返回是否真的量了；不写时间轴、不触发渲染。
    """
    if timeline.is_digital_human:
        return False
    need_style, _ = _style_decision(dict(timeline.subtitles or {}), mode)
    if not need_style:
        return False
    script = script_of_source(state, str(timeline.base.get("asset_id", "")))
    path = _source_path(state, timeline)
    if script is None or path is None:
        return False
    samples = _pick_samples(script, _source_ranges(timeline, ranges_of(brolls)))
    if len(samples) < 2:
        return False
    _measure_style(state, path, samples)
    return True


def _generation_script(script, timeline):
    """生成台词用的文案：源帧 → 工程帧（帧率相同时原样返回，旧工程不受影响）。"""
    return script_at_fps(script, source_fps_of(timeline), project_fps_of(timeline))


def _source_ranges(timeline, ranges) -> list[tuple[int, int]]:
    """工程帧区间 → 源帧区间（只给"去源视频抽帧量样式"用）。"""
    return scale_ranges(ranges, project_fps_of(timeline), source_fps_of(timeline))


def _style_decision(subtitles: dict, mode: str) -> tuple[bool, bool]:
    """要不要量样式、要不要替换老样式。返回 (need_measure, replace_legacy)。"""
    if not subtitles.get("style"):
        return True, False
    kind = str((subtitles.get("style_source") or {}).get("kind") or "")
    if kind == MANUAL_STYLE or kind == MEASURED_STYLE:
        return False, False
    # 旧工程：有样式但没有来源标记。自动 regenerate 时按原片重测替换。
    legacy = mode == MODE_REGENERATE
    return legacy, legacy


def _script_source(timeline, script) -> dict:
    """生成行的来源标记：哪条源片的哪一版 OCR 文案（旧数据没有 source 也能读）。"""
    asset_id = str(getattr(script, "asset_id", "") or timeline.base.get("asset_id", ""))
    return {"kind": "script", "asset_id": asset_id,
            "script_version": script_cache_version()}


def _composed_lines(work, script, timeline, subtitles: dict, mode: str,
                    ranges) -> list[dict]:
    """保留行 + 按文案生成的行；生成行标来源，同文同时间的旧行沿用旧 id/动画/花字。

    regenerate（显式"按原片重建字幕"）只重建替换段：区间外的手建/导入行补回来，
    不静默吞用户数据（它们留数据、由可见性决定不烧）。
    """
    old_lines = list(subtitles.get("lines") or [])
    lines = _compose(work, _generation_script(script, timeline), timeline.fps,
                     _script_source(timeline, script) if script else None)
    lines = carry_over_lines(lines, old_lines)
    if mode == MODE_REGENERATE:
        lines = outside_lines(lines, old_lines, ranges)
    return lines


def _compose(work, script, fps=30, source: dict | None = None) -> list[dict]:
    """保留行 + 按脚本生成的行，合成一条 id 唯一的字幕轨。"""
    if script is None or not work.regenerate:
        return work.keep
    generated = subtitle_lines(script, work.regenerate, fps, ORIGIN_GENERATED, source)
    return merge_lines(work.keep, generated) if generated else work.keep


def _retimed(state, timeline, subtitles: dict, ranges, old_ranges) -> tuple[dict, str]:
    """拖区间后的字幕：保留文字 → 夹进新区间 → 空缝按文案补。"""
    need_style = not subtitles.get("style")
    script = script_of_source(state, str(timeline.base.get("asset_id", "")))
    lines = retime_lines(list(subtitles.get("lines") or []), ranges,
                         _generation_script(script, timeline), timeline.fps,
                         old_ranges)
    messages: list[str] = []
    if need_style and script is not None and lines:
        lines, messages = _with_measured_style(
            state, timeline, script, ranges, lines, subtitles, replace_legacy=False)
    subtitles.update({"enabled": bool(lines), "lines": lines})

    gap_count = len(uncovered_ranges(lines, ranges)) if script is None else 0
    if gap_count:
        messages.append(
            f"拖过区间后有 {gap_count} 处新画面还没字幕（没读到源片文案），"
            f"请手动补一条或重新分析")
    return subtitles, "；".join(messages)


def _followed(state, timeline, subtitles: dict, ranges, old_ranges,
              fill: bool = True) -> tuple[dict, str]:
    """follow：字幕跟着空镜平移，拉长补行、缩短夹紧；夹剩的短行不删。

    fill=False 就是 clamp：只夹紧/平移/删被删段的行，不去读源片文案生成新行；
    旧工程也不会顺带量样式（量样式是显式动作，见 routes_subtitles 的 measure）。
    """
    script = script_of_source(state, str(timeline.base.get("asset_id", ""))) if fill else None
    before = list(subtitles.get("lines") or [])
    lines = carry_over_lines(follow_lines(
        before, old_ranges or ranges, ranges, _generation_script(script, timeline),
        timeline.fps), before)
    messages: list[str] = []
    if not subtitles.get("style") and script is not None and lines:
        lines, messages = _with_measured_style(state, timeline, script, ranges, lines,
                                               subtitles, False)
    return {**subtitles, "enabled": bool(lines), "lines": lines}, "；".join(messages)


def _with_measured_style(state, timeline, script, ranges, lines, subtitles,
                         replace_legacy: bool):
    """量样式并写进 subtitles；量不到就把原样式留着并说人话。

    `probe_style` 现在会把「低置信度 + 颜色/字号不统一」挡在门外（返回无 style、
    无 line_styles）：这里什么都不写，**绝不落低置信度的逐行 override**（那正是
    紫色行残留的来源）。
    """
    result = _probe(state, timeline, script, ranges, lines)
    messages = list(result.warnings)
    if result.style is None:
        if result.font:
            # 样式量不准也要用认出来的字体：整段口播本来就只有一种字体。
            # 但只回填字体——已有样式/来源保持原样，别把用户手调的样式标成 measured。
            base = dict(subtitles.get("style") or SubtitleStyleSpec().to_dict())
            base["font"] = result.font
            subtitles["style"] = base
            if not subtitles.get("style_source"):
                subtitles["style_source"] = {
                    "kind": MEASURED_STYLE, "font": result.font,
                    "font_confidence": result.font_confidence,
                }
            messages.append(f"字幕样式没量准，但认出原片字体是「{result.font}」，整段已改用该字体")
            return lines, messages
        if replace_legacy and subtitles.get("style"):
            messages.append("重新量字幕样式没成功，沿用工程里原来的样式")
        return lines, messages
    if replace_legacy and subtitles.get("style"):
        messages.append("工程里原来的字幕样式没有来源标记（旧版本），已按原片重新量并替换")
    subtitles["style"] = result.style
    subtitles["style_source"] = result.source or {"kind": MEASURED_STYLE}
    styled = [_line_with_override(line, result.line_styles) for line in lines]
    return styled, messages


def _probe(state, timeline, script, ranges, lines) -> ProbeResult:
    """读源片 → 逐行量 → 判断能不能用。量不了就静默退回（显式接口另外拦）。"""
    path = _source_path(state, timeline)
    # 量样式要真的去源视频抽帧，所以取样帧必须换回源帧；旧工程恒等
    samples = _pick_samples(script, _source_ranges(timeline, ranges)) if path else []
    if len(samples) < 2:
        return ProbeResult()
    measurement = _measure_style(state, path, samples)
    if measurement is None:
        return ProbeResult()
    options = getattr(state.config, "style_probe", None) or {}
    return probe_style(measurement, lines, options=ProbeOptions.from_dict(options))


def _measure_style(state, path: Path, samples: list[dict]):
    """量一次（进程内/落盘缓存 + 同键 in-flight 合并）；实现在 style_warm。

    为什么放那边：style_warm 的预热和这里必须共用同一份量测，否则两边同时进入
    （分析完立刻点进编辑器）会各量一遍满核 CPU。延迟 import 躲开循环依赖。
    """
    from . import style_warm
    return style_warm.measure_style_once(state, path, samples)


def _source_path(state, timeline) -> Path | None:
    """源片在素材库里的真实路径。工程没配源片就量不了样式。"""
    asset_id = str(timeline.base.get("asset_id", ""))
    if not asset_id:
        return None
    try:
        return Path(state.library_factory([asset_id]).path_of(asset_id))
    except (AssetNotFound, KeyError, OSError):
        return None


def _script_or_raise(state, timeline, action: str):
    script = script_of_source(state, str(timeline.base.get("asset_id", "")))
    if script is None:
        raise SubtitleWorkError(
            f"没读到这条片子的文案，{action}需要源片文案。请先重新分析一次（会命中缓存）")
    return script


def _ranges_of_timeline(timeline) -> list[tuple[int, int]]:
    return ranges_of([broll.to_dict() for broll in timeline.brolls_sorted()])


def _pick_samples(script, ranges) -> list[dict]:
    """从源片文案里挑样本：优先落在替换段内的，最多 34~40 行。"""
    captions = [item for item in script.captions if _usable_caption(item)]
    inside = [item for item in captions if _in_ranges(item, ranges)]
    pool = inside if len(inside) >= 2 else captions
    if len(pool) < 2:
        return []
    chosen = _spread(pool)
    return [{"start_frame": item.start_frame, "end_frame": item.end_frame,
             "text": item.text.strip()} for item in chosen]


def _usable_caption(caption) -> bool:
    text = str(caption.text or "").strip()
    return (len(text) >= STYLE_MIN_TEXT_CHARS and "\n" not in text
            and caption.frames >= 4)


def _in_ranges(caption, ranges) -> bool:
    return any(caption.start_frame < end and start < caption.end_frame
               for start, end in ranges)


def _spread(captions: list, limit: int = STYLE_SAMPLE_LIMIT) -> list:
    """等距挑几行，别全挤在开头（颜色/字号分布更全）。"""
    if len(captions) <= limit:
        return list(captions)
    step = (len(captions) - 1) / (limit - 1)
    picked = [round(index * step) for index in range(limit)]
    return [captions[index] for index in dict.fromkeys(picked)]


def _line_with_override(line: dict, overrides: dict[str, dict]) -> dict:
    """把逐行量测覆盖并进这条字幕行；用户手调过的行不动（审计 P2-9）。"""
    patch = overrides.get(str(line.get("id")))
    if not patch:
        return line
    existing = line.get("style_override")
    if isinstance(existing, dict) and existing.get("_manual"):
        return line
    merged = {**(existing or {}), **patch}
    return {**line, "style_override": merged}
