"""读画面上的口播字幕。

视频把口播文案烧在画面上了（大字幕），所以**不需要 ASR** —— 让多模态模型直接读。

**字幕的起止从哪来**：`caption_track` 本地逐帧比像素找出"屏幕上什么时候换的字"，
我们只对每一段问模型写的是什么。
⚠️ 别用"每 1.5 秒问一次"的采样点当字幕起点 —— 实测最多晚 53 帧（1.77 秒），
烧成字幕完全跟不上音频。

**一条上屏读多帧、取稳定帧**（2026-11-14 改）：入场动画没播完时只看得见前几个字，
只读一帧会读成「48的学员陈姐」「惊艳了所」这种半截。现在每条上屏取动画稳定后的
2~3 帧，一起发出去，取几张里一致的那份；读不一样时用最后一张（动画最完整）。

**一次只发同一条字幕的几帧**：以前一批塞 3 条不同字幕，模型会把相邻两条串起来
（「搬至搬到了您的手机机上」）。同一句的几帧不存在"串行"问题。

三条实测出来的硬约束，别再自己试一遍：
  · **一次请求最多 3 张图**。发 5 张会把相邻两条字幕互换，发 10 张整体错位，
    而且答案通顺成句、看起来完全正常 —— 那是最坏的一种错。
  · **token 上限给到 2000 以上**。这个模型先思考再回答，额度紧了正文直接空串。
  · **抽帧一律按帧号**，不按时间（时间会漂）。
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ...domain.video.script import Caption, VideoScript
from ...domain.video.sentences import merge_near_same
from ..media import probe
from . import cache
from .caption_track import caption_intervals
from .vision import (VisionUnavailable, ask_json, current_model, extract_frames,
                     ocr_width)

CACHE_NAME = "video_scripts.json"
#: 版本变了老缓存整份作废。2026-11-14 +1：改成"一条上屏多帧读、取稳定帧"，
#: 提示词和批次口径都变了 —— 旧缓存里那些半截/串行的文字不能再用。
#: 2026-11-20 +1：修了动画合并把「空字幕段上模型幻觉的字」拼进真字幕的 bug
#: （709-720 空段读出「动作极简单」+ 720-751「动作轻柔简单」被拼成
#: 「动作极简单，动作轻柔简单」），旧缓存里这种错字必须作废；分镜计划缓存的
#: key 也带这个版本（match_cache_key.SCRIPT_VERSION），会跟着失效。
CACHE_VERSION = "9"

#: 每条上屏读几帧（同一条字幕的动画稳定段），一次请求就发这几张。
FRAMES_PER_SPOT = 3
#: 取帧位置（按条内相对位置）：动画播到三成以后字才基本出现完整。
STABLE_AT = (0.35, 0.60, 0.82)
MAX_TOKENS = 2400

#: 同时问几条字幕。并发的是"条"，不是"一条里的几帧"。
OCR_WORKERS = 4

PROMPT = """这是同一条竖屏口播视频里**同一条大字幕**的 {count} 张画面（同一句话，只是动画进度不同）：
{times}

这 {count} 张画面上叠加的是同一条字幕。请逐张把字幕读出来。

只回一个 JSON，不要别的文字：
{{"captions": [{{"n": 1, "text": "第 1 张上的字幕"}}, {{"n": 2, "text": "…"}}]}}

要求：
- {count} 张图就要有 {count} 条，一条都不能少，n 从 1 数到 {count}
- 原样照抄，不要改写、不要补标点、不要翻译、不要把相邻两张并成一条
- 同一张画面的字幕如果分两行显示，用 \\n 分隔两行；不要自己合并成一行
- 某张画面上没有大字幕（动画还没出现/字已经消失），那一条的 text 写空字符串
- 只读叠加的大字幕，不要读画面里本来就有的小字（免责声明、角标、水印）
"""


@dataclass(frozen=True)
class ScriptRun:
    """跑一轮读文案的结果。asked 是这轮真去读了模型的片子数（缓存命中的不算）。"""

    scripts: dict[str, VideoScript]
    asked: int
    skipped: list[str]


class BatchReader(Protocol):
    """问一条字幕的几帧上分别写着什么。回 [{"n": 1, "text": "…"}]。"""

    def __call__(self, frames: list[bytes], times: list[float]) -> list[dict]: ...


def mimo_batch_reader(key: str = "") -> BatchReader:
    """真的问多模态模型。"""

    def read(frames: list[bytes], times: list[float]) -> list[dict]:
        # 只回 JSON 的 OCR 任务关掉深度思考：实测端到端 75~81s → 32~43s、
        # 26 条文字逐条精确一致（2026-11-19）。MAX_TOKENS 维持 2400 不动。
        data = ask_json(frames, prompt_for(times), key=key, max_tokens=MAX_TOKENS,
                        thinking="disabled")
        return list((data or {}).get("captions") or [])

    return read


def prompt_for(times: list[float]) -> str:
    """把这几帧的时间写进提示词 —— 模型照着 t 回，我们对得回来。"""
    listed = "；".join(f"第{index + 1}张 t={sec:.1f}s" for index, sec in enumerate(times))
    return PROMPT.format(count=len(times), times=listed)


def spots_of(video, start_frame: int = 0, end_frame: int = 0
             ) -> list[tuple[int, int, tuple[int, ...]]]:
    """每条上屏要问模型哪几帧：动画播到稳定段之后取，别读淡入时的半截字。"""
    return [(start, end, _stable_frames(start, end))
            for start, end in caption_intervals(video, start_frame, end_frame)]


def _stable_frames(start: int, end: int) -> tuple[int, ...]:
    """条内取 2~3 帧（太短的段自动去重成 2 帧或 1 帧）。"""
    span = end - start
    if span <= 1:
        return (start,)
    return tuple(sorted({start + min(span - 1, max(1, int(span * ratio)))
                         for ratio in STABLE_AT}))


def read_captions(video, *, key: str = "", reader: BatchReader | None = None,
                  start_frame: int = 0, end_frame: int = 0) -> list[Caption]:
    """一条片子的某个范围里，每段字幕各读到什么字。

    每条字幕单独问（一次发它的几帧，取稳定帧）；单条失败只当那条是空字幕，
    不炸整条片子（模型偶尔抽风不该让整条配镜白跑）。
    """
    info = probe(video)
    spots = spots_of(video, start_frame, end_frame)
    if not spots:
        return []

    read = reader or mimo_batch_reader(key)
    panels = _extract_all(video, spots, info.fps)
    captions = _read_all(read, spots, panels, info.fps)
    # 同文/近似同文合并放在最后一步：先把动画半截并回整句，再去掉重复的整句。
    return merge_near_same(merge_animated_text(merge_same_text(captions)))


def merge_animated_text(captions: list[Caption]) -> list[Caption]:
    """把字幕入场动画造成的半截文字并回整句。

    剪映的缩小/放大动画会让画面前几帧只出现前几个字：检测器会先切出
    「没有」0.2 秒，再切出「没有难度」1.3 秒。OCR 逐段读出来就是两条，
    成片会先闪一下短句。相邻两段如果后段包含前段（前缀/同句），起点提前到
    前一段起点、文本用后段（后段是动画播完的完整字幕）；前段只是短、又只和
    后段共享开头两字（空字幕段上模型幻觉出的几个字也算这种），**丢弃前段**，
    绝不拼成「前段，后段」——那会把错字写进文案（2026-11-20 真实事故）。
    """
    merged: list[Caption] = []
    for caption in captions:
        previous = merged[-1] if merged else None
        if previous is not None and _same_text_run(previous, caption):
            merged[-1] = Caption(start_frame=previous.start_frame,
                                 end_frame=caption.end_frame,
                                 text=_merged_text(previous.text, caption.text))
        else:
            merged.append(caption)
    return merged


def _merged_text(first: str, second: str) -> str:
    """同一句动画的两段文字 → 后段那句完整的，前段一律不保留。

    后段是动画播完的整句；前段要么是它的前缀/子串，要么是**空字幕段上模型
    幻觉出来的几个字**（2026-11-20 案例：709-720 画面上根本没有大字幕，却读出
    「动作极简单」；720-751 才是「动作轻柔简单」）。以前这里拼成「前段，后段」，
    把幻觉字写进了文案缓存，用户验收时抓出来。
    """
    one = str(first or "").strip()
    two = str(second or "").strip()
    return two or one


def _same_text_run(first: Caption, second: Caption) -> bool:
    """两段是不是同一句的字幕动画半截（它只判"该不该并"，文本取舍在 _merged_text）。"""
    if second.start_frame - first.end_frame > 3:
        return False
    one = str(first.text or "").strip()
    two = str(second.text or "").strip()
    if not one or not two or one == two:
        return False
    if two.startswith(one) or one in two:
        return True
    # 动画播到一半先出「没有难度」，下一段才接「没有复杂高难度的动作」：
    # 短片段和下一段开头重合时并成一条，别先闪一条短字幕；但文本只留后段 ——
    # 前段可能是动画半截，也可能是空字幕段上的幻觉。
    return (first.end_frame - first.start_frame <= 15
            and second.frames >= first.frames * 1.5
            and len(one) <= 5 and two.startswith(one[:2]))


def merge_same_text(captions: list[Caption]) -> list[Caption]:
    """把首尾相接、文字相同的两段合成一段。

    新检测器为了不漏渐变切换，会在同一个字还没换完时多报一个切换点；
    OCR 两段都读到同一句，时间轴却会显示两条重复字幕（v06 实测过）。
    只有 `前一段的止 == 后一段的起` 才合并：隔了空档的同句是真的说了两遍。
    """
    merged: list[Caption] = []
    for caption in captions:
        previous = merged[-1] if merged else None
        if (previous is not None and caption.text
                and previous.text == caption.text
                and previous.end_frame == caption.start_frame):
            merged[-1] = Caption(previous.start_frame, caption.end_frame, previous.text)
            continue
        merged.append(caption)
    return merged


def _extract_all(video, spots, fps) -> list[list[bytes]]:
    """一次把每条字幕要的几帧并发抽出来，再按条切开 —— 别一条开一个线程池。"""
    wanted = [frame for _, _, chosen in spots for frame in chosen]
    frames = extract_frames(video, wanted, width=ocr_width(), fps=fps)
    panels: list[list[bytes]] = []
    cursor = 0
    for _, _, chosen in spots:
        panels.append(frames[cursor:cursor + len(chosen)])
        cursor += len(chosen)
    return panels


def _read_all(read: BatchReader, spots, panels, fps) -> list[Caption]:
    """并发问各条字幕，按顺序返回。单条失败保持空字幕，不炸整条。"""
    with ThreadPoolExecutor(max_workers=OCR_WORKERS) as pool:
        futures = [pool.submit(_read_spot, read, spot, panel, fps)
                   for spot, panel in zip(spots, panels)]
        return [future.result() for future in futures]


def _read_spot(read: BatchReader, spot, frames: list[bytes], fps) -> Caption:
    start, end, chosen = spot
    times = [frame / float(fps) for frame in chosen]
    try:
        answers = read(frames, times)
    except VisionUnavailable:
        answers = []
    return Caption(start_frame=start, end_frame=end,
                   text=_stable_text(_answers_of(answers, len(chosen))))


def _answers_of(answers: list[dict], count: int) -> list[str]:
    """按 n 把答案对回这一条的几帧；模型没回的补空串。"""
    given: dict[int, str] = {}
    for item in answers:
        position = _number_of(item)
        if position:
            given[position] = str(item.get("text", "")).strip()
    return [given.get(position + 1, "") for position in range(count)]


def _stable_text(texts: list[str]) -> str:
    """几帧里取最稳定的那份字：多数一致就用它；全不一样就用最后一张（动画最完整）。"""
    filled = [text for text in texts if text]
    if not filled:
        return ""
    counts = Counter(filled)
    top = max(counts.values())
    return [text for text in filled if counts[text] == top][-1]


def dense_rescan(video, ranges, *, step_frames: int | None = None,
                 max_requests: int | None = None,
                 reader: BatchReader | None = None, key: str = "") -> object:
    """显式密集补扫（实现在 dense_script.py，避免本文件超 400 行硬上限）。

    只扫给定帧范围（一般是空镜覆盖区间），默认步长 12 帧、一次 3 帧、请求数有上限；
    **默认不参与任何分析流程** —— 只有显式调用才会多花模型钱。
    """
    from .dense_script import (DENSE_MAX_REQUESTS, DENSE_STEP_FRAMES,
                               read_captions_dense)
    return read_captions_dense(
        video, ranges,
        step_frames=DENSE_STEP_FRAMES if step_frames is None else step_frames,
        max_requests=DENSE_MAX_REQUESTS if max_requests is None else max_requests,
        reader=reader, key=key)


def merge_dense_captions(existing, dense):
    """把密集补扫结果并回旧文案（实现在 dense_script.py）。"""
    from .dense_script import merge_dense_captions as _merge
    return _merge(existing, dense)


def suspect_ranges(existing, ranges, *, min_gap: int | None = None):
    """"哪里可能漏"的便宜钩子（实现在 dense_script.py）。"""
    from .dense_script import DENSE_STEP_FRAMES, suspect_ranges as _suspect
    return _suspect(existing, ranges,
                    min_gap=DENSE_STEP_FRAMES if min_gap is None else min_gap)


def read_scripts(videos: dict[str, Path], cache_path, *, key: str = "",
                 force: bool = False, reader: BatchReader | None = None,
                 ranges: dict[str, tuple[int, int]] | None = None) -> ScriptRun:
    """把一批片子读成文案。缓存里有的直接复用，只读缺的那些。

    ranges 是 {asset_id: (起帧, 止帧)}：默认 (0, 0) = 整条片子都读。
    """
    cached = {} if force else load_scripts(cache_path)
    read = reader or mimo_batch_reader(key)

    scripts: dict[str, VideoScript] = {}
    asked = 0
    skipped: list[str] = []

    for asset_id, path in videos.items():
        if asset_id in cached:
            scripts[asset_id] = cached[asset_id]
            continue

        first, last = (ranges or {}).get(asset_id, (0, 0))
        captions = read_captions(path, key=key, reader=read,
                                 start_frame=first, end_frame=last)
        if not any(caption.text for caption in captions):
            # 一条字幕都没读到 —— 多半是模型整批空回了。**不写缓存**：
            # 写进去就等于宣布"这条片子没文案"，下一轮配镜会安静地配不出东西来。
            skipped.append(asset_id)
            continue

        scripts[asset_id] = VideoScript(asset_id=asset_id, captions=tuple(captions))
        asked += 1
        # 一条一存（中途被打断不丢钱），循环结束后再存一次 ——
        # 循环里这一存覆盖不到后面那些缓存命中的条目，上一轮真丢过一条。
        save_scripts(cache_path, scripts)

    save_scripts(cache_path, scripts)
    return ScriptRun(scripts=scripts, asked=asked, skipped=skipped)


def _number_of(item) -> int:
    """模型有时把 n 写成字符串、有时干脆不给。给不出序号的整条丢掉。"""
    try:
        return int(item.get("n", 0))
    except (AttributeError, TypeError, ValueError):
        return 0


def load_scripts(path) -> dict[str, VideoScript]:
    """读缓存。版本对不上就整个作废 —— 提示词或口径改了，老文案不能再用。"""
    return cache.load(path, cache_version(), VideoScript.from_dict)


def save_scripts(path, scripts: dict[str, VideoScript]) -> None:
    cache.save(path, cache_version(), scripts, dump=VideoScript.to_dict)


def cache_version() -> str:
    """缓存版本 = 口径版本 + 当前模型 + 抽帧宽度。

    模型或读字宽口径变了（换 provider、调 MIMO_OCR_FRAME_WIDTH），旧文案不能复用：
    否则切了模型服务还拿着上一个模型读出来的字。**每次调用现算**，别在 import
    时算死（模块加载时还不知道当前 provider）。
    """
    return f"{CACHE_VERSION}|{current_model()}|{ocr_width()}"
