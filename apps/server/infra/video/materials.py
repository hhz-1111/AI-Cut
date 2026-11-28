"""读懂空镜素材：每条抽几帧问模型"画面里是谁、几个人、什么场景、在做什么"。

用户 2026-11-06 定的原则：**分类是用户上传时选的，AI 不重新分类**。
AI 只补充画面属性（人数/身份关系/场景尺度/景别/动作），方便在同一分类里挑得更准；
如果画面和分类明显不符，只给一条"建议改分类"的提示，前端问用户，AI 不自动改。

为什么要缓存：调模型要花钱，而配镜会反复读同一批素材。
缓存按**内容哈希**存：同一段素材被复制到两个项目里只问一次模型。
提示词里带了分类说明，所以缓存里记下"当时是按哪个分类问的"；
同一段素材在别的分类里复用时，不会拿错分类的"改类建议"。

为什么在 infra：抽帧要调 ffmpeg、判断要调外部模型。domain 只认画像长什么样。
"""

import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ...domain.video.materials import (
    ROLES,
    SCENE_SCALES,
    SETTINGS,
    MaterialProfile,
)
from ..media import LibraryEntry, ProbeError, probe
from .. import llm_presets
from . import cache
from .vision import (FRAME_WIDTH, ask_json, current_model, current_provider,
                     extract_frame)

CACHE_NAME = "materials_profile.json"
PROFILE_VERSION = "4"   # 提示词或抽帧方式一变就 +1，老缓存自动作废


def frame_width() -> int:
    """素材画像抽帧宽度：当前 provider 预设 + MIMO_FRAME_WIDTH 覆盖（0 = 原尺寸）。"""
    provider = current_provider()
    preset = llm_presets.preset_of(provider) if provider else None
    return llm_presets.effective_width(preset, "profile_width", "MIMO_FRAME_WIDTH",
                                       FRAME_WIDTH)


def cache_version() -> str:
    """缓存版本 = 口径版本 + 当前模型 + 抽帧宽度。

    换 provider 或改抽帧宽度后旧画像不能复用。**每次调用现算**，别在 import 时
    算死（模块加载时还不知道当前 provider）。
    """
    return f"{PROFILE_VERSION}|{current_model()}|{frame_width()}"

# 一条素材抽 3 帧：开头、中间、结尾。空镜素材常常夹着切镜，只看一帧会漏
FRAME_RATIOS = (0.15, 0.5, 0.85)

#: 读懂一批素材时并发几路。73 条串行要十几分钟，4 路能压到三四分钟；
#: 再高会撞平台限流（vision 里有全局并发上限兜着）。
PROFILE_WORKERS = 4

PROMPT = """这是同一段竖屏空镜素材里不同时刻的 3 张画面（按时间先后）。

这段素材在素材库里的分类是「{category}」。
这个分类的说明（用户写的，就是判定标准，最权威）：
{note}

同项目下的其它分类（只有画面**明显**不符合「{category}」时，才建议改到其中一个）：
{menu}

只回一个 JSON，不要别的文字：
{{"summary": "一句话：谁、在做什么、什么场景",
 "tags": ["3~6 个短词"],
 "on_screen_text": "画面上叠加的文字，原样照抄；没有就写空字符串",
 "people": "1人 | 2人 | 3~5人 | 多人 | 无人物",
 "roles": "老师本人 | 老师+学员 | 素人 | 学员 | 混合 | 无人物",
 "scene_scale": "特写 | 近景 | 中景 | 全景 | 大场景",
 "setting": "教室 | 居家 | 舞台 | 户外 | 其他",
 "action": "一句话：这个镜头里的人在做什么动作",
 "shot_notes": "构图/机位补充，比如手机支架入镜、舞台远景、局部特写；没有就空字符串",
 "intents": ["这段画面适合配什么话，3~6 个短词"],
 "suggested_category": "只有画面明显不符合「{category}」才填，从上面的分类清单里原样选一个；否则空字符串",
 "conflict_reason": "为什么觉得不符合；没有就空字符串"}}

判定顺序（先人数/空间，再身份关系，最后景别）：
1. 人数和空间最重要：几个人在同框、场地多大、是不是舞台/大教室/全景。
2. 身份关系由分类说明决定：分类说"老师"就是老师；说"素人"就是普通学员/素人，
   即使动作很标准、即使有两个人一起练，也不是老师带学员。
3. 场景尺度：特写/近景/中景/全景/大场景；大场景看的是"群练氛围"，不要求一定拍到 5 个人以上。
4. intents 只写这段画面对得上的人话，不要硬凑。

重要：**不要自己给素材重新分类**。分类是用户上传时定的，
只有画面和分类说明明显矛盾时才填 suggested_category；拿不准就留空。
"""


@dataclass(frozen=True)
class ProfileRun:
    """跑一轮画像的结果。asked 是这轮真去问了模型的条数（缓存命中、同内容复用的不算）。"""

    profiles: dict[str, MaterialProfile]
    asked: int
    skipped: list[str]


class MaterialReader(Protocol):
    """问一条素材：画面在演什么。回模型给的原始 JSON。"""

    def __call__(self, path: Path, info, prompt: str) -> dict | None: ...


def mimo_reader(key: str = "") -> MaterialReader:
    """真的问多模态模型 —— 抽 3 帧，回一段 JSON。"""

    def read(path: Path, info, prompt: str) -> dict | None:
        frames = [extract_frame(path, int(info.frame_count * ratio), width=frame_width())
                  for ratio in FRAME_RATIOS]
        # 上限给得宽：这个模型先思考再回答，复杂画面能把额度全花在思考上、正文空串。
        return ask_json(frames, prompt, check=_has_summary, key=key, max_tokens=3000)

    return read


def build_prompt(project, category: str) -> str:
    """按"这个分类"生成提示词：分类说明就是 AI 的判定标准。"""
    note = project.note_of(category) if project is not None else ""
    menu = "\n".join(
        f"- {item.name}：{item.note or '（没有说明）'}"
        for item in (project.categories if project is not None else ())
        if item.name != category) or "- （这个项目没有其它分类）"
    return PROMPT.format(category=category or "（未分类）",
                         note=note or "（这个分类还没写说明，按画面本身描述即可）",
                         menu=menu)


def profile_library(entries: list[LibraryEntry], cache_path, *, key: str = "",
                    force: bool = False, reader: MaterialReader | None = None,
                    catalog=None, on_progress=None) -> ProfileRun:
    """给一批空镜素材建画像。缓存里有的、以及同内容的其他位置都直接复用。

    entries 由调用方筛好：只传"登记过的项目分类里的文件"，源片不参与画像。
    catalog 提供每个分类的说明（提示词要用），不传就只报分类名。
    on_progress(done, total) 是进度回调（按唯一内容算，两个项目复制只算一条）。
    """
    cached = {} if force else load_cache(cache_path)
    read = reader or mimo_reader(key)
    groups = list(_by_content(entries).items())
    profiles, skipped, asked = _profile_groups(groups, cached, read, catalog,
                                               cache_path, on_progress)
    save_cache(cache_path, cached)
    return ProfileRun(profiles=profiles, asked=asked, skipped=skipped)


def _profile_groups(groups, cached: dict, read, catalog, cache_path, on_progress):
    """缓存命中的直接摊开；没命的并行问模型。返回 (画像, 跳过, 实际问了几条)。"""
    profiles: dict[str, MaterialProfile] = {}
    skipped: list[str] = []
    asked = 0
    with ThreadPoolExecutor(max_workers=PROFILE_WORKERS) as pool:
        pending: dict = {}
        for index, (digest, group) in enumerate(groups, start=1):
            visual = cached.get(digest)
            if visual is None:
                pending[pool.submit(_visual_for, group[0].path, read,
                                    _prompt_of(group[0], catalog))] = (
                    index, digest, group)
                continue
            _attach(profiles, group, visual, digest)
            _notify(on_progress, index, len(groups))

        for future in as_completed(pending):
            index, digest, group = pending[future]
            visual = future.result()
            if visual is None:
                skipped.extend(entry.asset_id for entry in group)
            else:
                cached[digest] = visual
                asked += 1
                # 一条一存：整轮要几分钟，中间被打断不该把问过的全丢掉（那都是花了钱的）
                save_cache(cache_path, cached)
                _attach(profiles, group, visual, digest)
            _notify(on_progress, index, len(groups))
    return profiles, skipped, asked


def _prompt_of(entry: LibraryEntry, catalog) -> str:
    project = catalog.by_id(entry.project) if catalog is not None else None
    return build_prompt(project, entry.category)


def _attach(profiles: dict, group: list[LibraryEntry], visual: dict,
            digest: str) -> None:
    """同内容的一批位置各拿一份画像（位置不同，画面相同）。"""
    for entry in group:
        profiles[entry.asset_id] = _profile_of(entry, visual, digest)


def _notify(on_progress, done: int, total: int) -> None:
    if on_progress is not None:
        on_progress(done, total)


def content_hash(path) -> str:
    """文件内容的 sha256。按块读，别整读进内存（素材单条能到几十 MB）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _by_content(entries: list[LibraryEntry]) -> dict[str, list[LibraryEntry]]:
    """按内容哈希分组。同一段素材在多个项目里各放一份时，只问一次模型。"""
    groups: dict[str, list[LibraryEntry]] = {}
    for entry in entries:
        groups.setdefault(content_hash(entry.path), []).append(entry)
    return groups


def _visual_for(path, read: MaterialReader, prompt: str) -> dict | None:
    """问一条素材。不是视频、探测不了、模型答不上来 → None（跳过，不拖垮整轮）。

    模型彻底调不通（key 错、额度空）会让 VisionUnavailable 直接冒出去 ——
    那种情况要立刻停下来喊人，而不是安静地把整个库都标成"跳过"。
    """
    try:
        info = probe(path)
    except ProbeError:
        return None
    if not info.has_video or info.frame_count <= 0:
        return None

    data = read(Path(path), info, prompt)
    if not data:
        return None
    return _visual_dict(data, info)


def read_visual(path, key: str = "", reader: MaterialReader | None = None,
                project=None, category: str = "") -> dict | None:
    """读懂一条**还没进素材库**的素材（上传时预识别用）。

    跟入库后的画像走同一套抽帧和提示词，所以结果能直接写进同一份缓存 ——
    确认上传之后不用再花钱读一遍。
    """
    visual = _visual_for(path, reader or mimo_reader(key),
                         build_prompt(project, category))
    if visual is not None:
        visual["suggested_from"] = category
    return visual


def _visual_dict(data: dict, info) -> dict:
    """只留"画面本身"的字段。位置（项目/分类）不属于内容，不写进缓存。"""
    return {
        "summary": str(data.get("summary", "")).strip()[:200],
        "tags": _short_list(data.get("tags"), 6),
        "on_screen_text": str(data.get("on_screen_text", "")).strip()[:160],
        "intents": _short_list(data.get("intents"), 8),
        "people": _one_of(data.get("people"), ("1人", "2人", "3~5人", "多人", "无人物")),
        "roles": _one_of(data.get("roles"), ROLES),
        "scene_scale": _one_of(data.get("scene_scale"), SCENE_SCALES),
        "setting": _one_of(data.get("setting"), SETTINGS),
        "action": str(data.get("action", "")).strip()[:120],
        "shot_notes": str(data.get("shot_notes", "")).strip()[:120],
        "suggested_category": str(data.get("suggested_category", "")).strip()[:40],
        "conflict_reason": str(data.get("conflict_reason", "")).strip()[:120],
        "frames": int(info.frame_count),
        "fps": str(info.fps),
        "width": info.video.width,
        "height": info.video.height,
    }


def _short_list(value, limit: int) -> list[str]:
    return [str(item).strip()[:16] for item in (value or [])[:limit]
            if str(item).strip()]


def _one_of(value, choices: tuple[str, ...]) -> str:
    text = str(value or "").strip()
    return text if text in choices else ""


def _profile_of(entry: LibraryEntry, visual: dict, digest: str) -> MaterialProfile:
    """拼一条画像。改类建议只在"当时就是照这个分类问的"时才给。"""
    same_category = str(visual.get("suggested_from", "")) == entry.category
    return MaterialProfile(
        asset_id=entry.asset_id,
        filename=entry.filename,
        project=entry.project,
        group=entry.category,
        summary=str(visual.get("summary", "")),
        tags=tuple(visual.get("tags") or []),
        on_screen_text=str(visual.get("on_screen_text", "")),
        intents=tuple(visual.get("intents") or []),
        content_hash=digest,
        frames=int(visual.get("frames", 0)),
        fps=str(visual.get("fps", "30")),
        width=int(visual.get("width", 0)),
        height=int(visual.get("height", 0)),
        people=str(visual.get("people", "")),
        roles=str(visual.get("roles", "")),
        scene_scale=str(visual.get("scene_scale", "")),
        setting=str(visual.get("setting", "")),
        action=str(visual.get("action", "")),
        shot_notes=str(visual.get("shot_notes", "")),
        suggested_category=str(visual.get("suggested_category", "")) if same_category else "",
        conflict_reason=str(visual.get("conflict_reason", "")) if same_category else "",
    )


def profiles_from_cache(entries: list[LibraryEntry], cache_path) -> list[MaterialProfile]:
    """给素材库里的每条空镜拼出画像：位置来自素材库，画面来自缓存。

    缓存里没有的素材直接跳过（说明还没跑画像），不报错 ——
    配镜时少一条候选比整个跑不起来强；跑一次 profile_materials.py 就补上。
    """
    visuals = load_cache(cache_path)
    rows: list[MaterialProfile] = []
    for entry in entries:
        digest = content_hash(entry.path)
        visual = visuals.get(digest)
        if visual is None:
            continue
        rows.append(_profile_of(entry, visual, digest))
    return rows


def load_cache(path) -> dict[str, dict]:
    """读缓存：内容是"内容哈希 → 画面字段"。版本（模型+宽度）对不上就整份作废。"""
    return cache.load(path, cache_version(), lambda item: item)


def save_cache(path, visuals: dict[str, dict]) -> None:
    cache.save(path, cache_version(), visuals)


def _has_summary(data: dict) -> bool:
    return bool(str(data.get("summary", "")).strip())
