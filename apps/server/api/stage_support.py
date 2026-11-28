"""上传预识别：文件先落暂存区 → 抽首帧 → AI 认出画面思路 → 翻成分类建议。

用户定的流程（2026-11-01）：
    选文件（最多 20 条）→ AI 先认 → 列出每条的首帧和它给的建议分类
    → 人可以点开下拉改成别的分类 → 确认，才真正进素材库。

为什么确认前不落库：一旦进 `library/`，配镜就会挑到它；用户还没确认的分类
不该影响成片。所以先进 `workspace/staging/`（不参与扫盘），确认时再挪。

AI 分类**不额外调模型**：素材画像本来就给了 `strategy`（属于哪种画面思路），
而项目的每个分类都登记了同一种思路 —— 对得上就直接给建议；
多个分类共用一种思路（比如"老师带学员"和"助教老师"）时，用画面文字挑一个，
挑不准就留空让人自己选。

音频（mp3/wav/m4a…）也走这条路，但落点是**音乐库**：
`library/音乐库/音乐/` 或 `library/音乐库/音效/`。音乐库不登记进 `config/projects.json`，
因为音频不是空镜 —— 登记了就会混进配镜候选和素材库空镜列表。音频不读画面、
不抽首帧、不建缩略图（音乐库只要时长）。
"""

import getpass
import subprocess
from pathlib import Path
from shutil import copyfileobj, move

from ..domain.video.category_hint import suggest_category
from ..domain.video.project import Project
from ..infra.media import find_ffmpeg, free_path, probe, safe_filename
from ..infra.video.materials import (
    content_hash,
    load_cache,
    read_visual,
    save_cache,
)
from .library_pages import entry_at, material_row
from .material_profile import profile_cache_path

#: 同时能挂多少条待确认。用户定的上限（2026-11-22 从 10 调到 20）
MAX_PENDING = 20

#: 音频资产落在库里的位置：音乐库不登记进 projects.json，音频只从音乐库接口出。
AUDIO_PROJECT = "音乐库"
AUDIO_CATEGORIES = ("音乐", "音效")

#: 素材质量门：本地就能算，不花钱。**只提醒不拦** —— 用户可能就是要那条
MIN_LONG_SIDE = 1000
MIN_MATERIAL_SEC = 1.0

#: 抽首帧的时间点。用 0.2 秒而不是第 0 帧：很多素材第一帧是黑的
THUMB_SEC = 0.2
THUMB_WIDTH = 320


class StageError(ValueError):
    """暂存这一步做不下去（不是视频、超上限、项目不存在…）。消息给人看。"""


def default_uploader() -> str:
    """没填上传人就用系统用户名。

    本地部署时一台机器就一个人，**不该逼着每次上传都输一遍名字**；
    真有几个人共用一台机器，界面上还能改。
    """
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 —— 取不到就别记，不该因为记名字让上传失败
        return ""


def stage_one(state, project: str, upload) -> dict:
    """收一条文件：存到暂存区、抽首帧、问 AI、给分类建议。"""
    pending = state.staging.count(project)
    if pending >= MAX_PENDING:
        raise StageError(f"最多同时待确认 {MAX_PENDING} 条，先确认或撤掉几条再传")

    staging_id, target = state.staging.create(upload.filename or "upload.mp4", project)
    try:
        with target.open("wb") as out:
            copyfileobj(upload.file, out)
        return _analyse(state, project, staging_id, target)
    except (StageError, subprocess.CalledProcessError, OSError):
        state.staging.drop(staging_id)
        raise


def _analyse(state, project_id: str, staging_id: str, path: Path) -> dict:
    """文件已经落盘，认一下它是什么。"""
    info = _probe(path)
    if info.has_video and info.frame_count > 0:
        return _analyse_video(state, project_id, staging_id, path, info)
    if info.has_audio:
        return _analyse_audio(state, staging_id, path, info)
    raise StageError("这个文件里既没有画面也没有声音，换一个试试")


def _probe(path: Path):
    try:
        return probe(path)
    except Exception as exc:  # noqa: BLE001 —— 报错要给人话
        raise StageError("这个文件读不出媒体信息，换一个试试") from exc


def _analyse_video(state, project_id: str, staging_id: str, path: Path, info) -> dict:
    """视频：抽首帧 + 读画面 + 给分类建议。项目在这时校验（音频不用项目）。"""
    project = _project_of(state, project_id)
    thumb = state.staging.thumb_of(staging_id)
    _make_thumb(path, thumb)

    digest = content_hash(path)
    visual = _visual_of(state, path, digest)
    suggested, why = ("", "没配多模态模型的 key，先自己选分类")
    if visual:
        suggested, why = _category_hint(project, visual)

    row = state.staging.finish(
        staging_id, media_kind="video", content_hash=digest, strategy="",
        summary=str((visual or {}).get("summary", "")),
        intentions=list((visual or {}).get("intents") or []),
        duration_sec=round(info.duration_sec, 2), frames=info.frame_count,
        width=info.video.width, height=info.video.height,
        suggested_category=suggested, suggest_why=why,
        warnings=_quality_warnings(info), duplicate_of=duplicate_of(state, digest))
    return staged_dict(row)


def _analyse_audio(state, staging_id: str, path: Path, info) -> dict:
    """音频：只要时长。

    不读画面、不抽首帧 —— 模型听不出情绪，标签宁缺勿造；建议分类先给「音乐」，
    确认时人按需改成「音效」。
    """
    digest = content_hash(path)
    row = state.staging.finish(
        staging_id, media_kind="audio", content_hash=digest, strategy="",
        summary="", intentions=[], duration_sec=round(info.duration_sec, 2),
        frames=0, width=0, height=0, suggested_category=AUDIO_CATEGORIES[0],
        suggest_why=f"音频先按「{AUDIO_CATEGORIES[0]}」归，确认时可按需改成「{AUDIO_CATEGORIES[1]}」",
        warnings=[], duplicate_of=duplicate_of(state, digest))
    return staged_dict(row)


def _category_hint(project: Project, visual: dict) -> tuple[str, str]:
    hints = [str(visual.get("summary", ""))]
    hints += [str(item) for item in visual.get("intents") or []]
    hints += [str(item) for item in visual.get("tags") or []]
    return suggest_category(project, str(visual.get("suggested_category", "")), hints)


def _visual_of(state, path: Path, digest: str) -> dict | None:
    """先看画像缓存，没有再问模型 —— 问过就写回缓存，确认上传后不用再花钱读一遍。"""
    cache_path = profile_cache_path(state.config)
    cached = load_cache(cache_path)
    if digest in cached:
        return cached[digest]
    if not state.config.has_vision_key():
        return None
    visual = read_visual(path, key=state.config.vision_api_key)
    if visual:
        cached[digest] = visual
        save_cache(cache_path, cached)
    return visual


def confirm(state, project: str, assignments: list[tuple[str, str]], uploader: str) -> dict:
    """确认上传：按人改过的分类把文件挪进素材库。

    分类先整批校验：下拉里就是这些分类，出现不认识的说明前端状态坏了，
    整批不动比传一半强（传一半用户分不清哪条进去了）。
    音频和视频的合法分类不是一回事，按每一行自己的类型判。
    """
    uploader = uploader or default_uploader()
    for staging_id, category in assignments:
        row = state.staging.row_of(staging_id)
        if row is not None:
            _check_category(state, project, _kind_of(row), category)

    uploaded: list[dict] = []
    failed: list[dict] = []
    for staging_id, category in assignments:
        item, reason = _confirm_one(state, project, staging_id, category, uploader)
        if item is None:
            failed.append({"staging_id": staging_id, "reason": reason})
        else:
            uploaded.append(item)
    return {"uploaded": uploaded, "failed": failed}


def _confirm_one(state, project: str, staging_id: str, category: str,
                 uploader: str) -> tuple[dict | None, str]:
    """搬一条进库并拼成前端要的行；失败回 (None, 人话原因)。"""
    row = state.staging.row_of(staging_id)
    if row is None:
        return None, "这条已经不在待确认列表里了"
    try:
        folder = _folder_of(state, project, _kind_of(row), category)
        final = _move_into(folder, state.staging.path_of(row), row["filename"])
    except OSError as exc:
        return None, f"文件搬不进素材库：{exc}"

    state.staging.take(staging_id)
    state.staging.discard_folder(staging_id)
    entry = entry_at(state, final)
    if entry is None:
        return None, "进了库但认不出 id"
    # 先记上传人再拼行：拼行的时候会把元数据 join 进来，顺序反了上传人就是空
    state.material_meta.record(entry.asset_id, uploader)
    item = material_row(state, entry)
    if item is None:
        return None, "进了库但读不出文件信息"
    return {**item, "duplicate_of": row.get("duplicate_of", "")}, ""


def _kind_of(row: dict) -> str:
    """老暂存在这条字段之前建的，只有视频，默认当视频。"""
    return str(row.get("media_kind", "video"))


def _check_category(state, project: str, kind: str, category: str) -> None:
    if kind == "audio":
        if category not in AUDIO_CATEGORIES:
            raise StageError(
                f"音频只能放进「{AUDIO_CATEGORIES[0]}」或「{AUDIO_CATEGORIES[1]}」，"
                f"收到的是「{category}」")
        return
    found = state.config.projects.by_id(project)
    if found is None:
        raise StageError(f"没有「{project}」这个项目")
    if not found.is_category(category):
        raise StageError(f"「{project}」下没有「{category}」这个分类")


def _folder_of(state, project: str, kind: str, category: str) -> Path:
    if kind == "audio":
        return state.config.library_dir / AUDIO_PROJECT / category
    return state.config.library_dir / project / category


def _quality_warnings(info) -> list[str]:
    """上传时就地能看出来的毛病。**只提醒，不拦** —— 人自己判断要不要这条。

    都在本地算，不调模型、不花钱。画面是否几乎静止这条还没做（要再抽两帧比），
    等有需要再加。
    """
    out: list[str] = []
    if max(info.video.width, info.video.height) < MIN_LONG_SIDE:
        out.append(f"分辨率偏低（{info.video.width}×{info.video.height}），放进成片会糊")
    if info.duration_sec < MIN_MATERIAL_SEC:
        out.append(f"只有 {info.duration_sec:.1f} 秒，铺不满一个空镜段")
    return out


def staged_dict(row: dict) -> dict:
    """暂存行 → 前端要的形状。

    缩略图直接给**带 /api 前缀的完整 URL**：前端 <img src> 直接用，
    不用再拼一遍（其他接口的 URL 是前端自己拼的，这里给现成的更省事）。
    音频没有首帧，thumb_url 给空串。
    """
    return {
        "staging_id": row["staging_id"],
        "filename": row["filename"],
        "project": row["project"],
        "thumb_url": "" if _kind_of(row) == "audio"
                     else f"/api/staging/materials/{row['staging_id']}/thumb",
        "suggested_category": str(row.get("suggested_category", "")),
        "suggest_why": str(row.get("suggest_why", "")),
        "strategy": str(row.get("strategy", "")),
        "summary": str(row.get("summary", "")),
        "intentions": list(row.get("intentions") or []),
        "duration_sec": float(row.get("duration_sec") or 0.0),
        "width": int(row.get("width") or 0),
        "height": int(row.get("height") or 0),
        "warnings": list(row.get("warnings") or []),
        "duplicate_of": str(row.get("duplicate_of", "")),
    }


def duplicate_of(state, digest: str) -> str:
    """库里已经有同内容素材时，回它的 asset_id（仍然允许上传，只是提醒）。"""
    for entry in state.library_factory([]).entries():
        info = state.media_index.info_of(entry)
        if info and str(info.get("content_hash", "")) == digest:
            return entry.asset_id
    return ""


def _project_of(state, project_id: str) -> Project:
    found = state.config.projects.by_id(project_id)
    if found is None:
        raise StageError(f"没有「{project_id}」这个项目")
    return found


def _move_into(folder: Path, source: Path, filename: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = free_path(folder, safe_filename(filename))
    move(str(source), str(target))
    return target


def _make_thumb(source: Path, target: Path) -> None:
    """抽一小帧当列表缩略图。抽不出来不致命 —— 前端会显示占位。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
                    "-ss", str(THUMB_SEC), "-i", str(source), "-frames:v", "1",
                    "-vf", f"scale={THUMB_WIDTH}:-1", str(target)], check=False)
