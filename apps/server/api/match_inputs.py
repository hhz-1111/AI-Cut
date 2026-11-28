"""配镜流水线的前置输入：路径、读字幕、认项目、打标、素材画像。

为什么从 `matching_pipeline.py` 拆出来：流水线本体（检测 → 配镜 → 落盘）已经够长，
这些“把工程/源片/素材翻译成配镜输入”的活混在一起会超过 300 行的硬线。
拆开之后 pipeline 只管编排，这里只管输入，单测也能单独打桩。
"""

import json
from dataclasses import fields
from pathlib import Path

from ..domain.project import ProjectNotFound
from ..domain.timeline.timecode import parse_fps
from ..domain.video.brolls import DetectionConfig
from ..domain.video.project import detect_project, is_material
from ..domain.video.script import VideoScript
from ..infra.video import VisionUnavailable
from ..infra.video.materials import profiles_from_cache
from ..infra.video.scene_label_cache import label_units_cached
from ..infra.video.script_reader import load_scripts, read_captions, save_scripts


class MatchError(RuntimeError):
    """配镜前置条件不满足。消息直接给人看。"""


def paths_of(workspace: Path, config) -> dict[str, Path]:
    projects = config.projects_file or (workspace.parent / "config" / "projects.json")
    return {
        "scripts": workspace / "video_scripts.json",
        "pairs": workspace / "broll_pairs.json",
        "faces": workspace / "faces.json",
        "picks": workspace / "matching_picks_cache.json",
        "reuse": workspace / "reuse_history.json",
        "labels": workspace / "scene_labels_cache.json",
        "materials": config.library_dir.parent / "materials_profile.json",
        "projects": Path(projects),
    }


def record_of(state, project_id: str):
    try:
        return state.repository.get(project_id)
    except ProjectNotFound as exc:
        raise MatchError(str(exc)) from exc


def project_of(state, asset_id: str, script: VideoScript, paths: dict,
               digest: str, forced_project: str = "") -> object:
    if forced_project:
        project = state.config.projects.by_id(forced_project)
        if project is None:
            raise MatchError(f"没有「{forced_project}」这个项目，检查 config/projects.json")
        return project
    location = _location_project(state, asset_id)
    guess = detect_project("".join(script.spoken), state.config.projects,
                           face_person=_face_of(paths["faces"], asset_id, digest),
                           source_project=location)
    project = state.config.projects.by_id(guess.project_id)
    if project is None:
        raise MatchError("认不出这条片子属于哪个项目。可以点「换项目重新分析」手动选；"
                         "或者在文案里带上项目名/老师名（普拉提、瑜伽、示例老师甲、示例老师乙）再试")
    return project


def _location_project(state, asset_id: str) -> str:
    try:
        entry = state.library_factory([asset_id]).entry_of(asset_id)
    except Exception:  # noqa: BLE001 —— 源片刚被挪走时不该让整个任务炸
        return ""
    return entry.project


def _face_of(path: Path, asset_id: str, digest: str) -> str:
    """只认"记了同一个内容指纹"的人脸结果。旧缓存没有指纹就宁可不认，
    也不能拿换了源片之后的旧人脸去猜项目。"""
    if not path.is_file() or not digest:
        return ""
    try:
        entry = json.loads(path.read_text(encoding="utf-8")).get(asset_id, {})
    except (json.JSONDecodeError, AttributeError):
        return ""
    if entry.get("source_hash") != digest:
        return ""
    return str(entry.get("person", ""))


def script_of(state, asset_id: str, video: str, start_frame: int,
              total_frames: int, paths: dict, digest: str) -> VideoScript:
    scripts = load_scripts(paths["scripts"])
    key = f"{asset_id}@{digest}" if digest else asset_id
    cached = scripts.get(key)
    # 这次修复之前写进去的缓存可能已经是全空的：读到空文案当没缓存，重读一遍。
    if cached is not None and any(
            caption.text.strip() for caption in cached.captions):
        return cached
    try:
        captions = read_captions(video, key=state.config.vision_api_key,
                                 start_frame=start_frame, end_frame=total_frames)
    except VisionUnavailable as exc:
        raise MatchError(str(exc)) from exc
    if not any(caption.text.strip() for caption in captions):
        # 一条字幕都没读到 —— 多半是模型整批空回了。**不写缓存**：写进去就等于
        # 宣布"这条片子没文案"，下一轮配镜会安静地配不出东西来。
        raise MatchError(
            "这条片子没读到画面字幕（模型可能空回/字幕太小），先别配镜，稍后重试；"
            "如果确实没烧字幕，请换带字幕的源片")
    script = VideoScript(asset_id=asset_id, captions=tuple(captions))
    scripts[key] = script
    save_scripts(paths["scripts"], scripts)
    return script


def labels_of(state, script: VideoScript, units, project, paths: dict) -> list[dict]:
    items = [(script.text_between(unit.start_frame, unit.end_frame), unit.scene)
             for unit in units]
    if not items:
        return []
    try:
        return label_units_cached(state.config.vision_api_key, items, project,
                                  paths["labels"])
    except VisionUnavailable as exc:
        raise MatchError(str(exc)) from exc


def profiles_of(state) -> dict:
    config = state.config
    library = state.library_factory([])
    entries = [entry for entry in library.entries()
               if is_material(entry.project, entry.category, config.projects)]
    profiles = profiles_from_cache(entries,
                                   config.library_dir.parent / "materials_profile.json")
    if not profiles:
        raise MatchError("素材库还没有画像。先跑 scripts/profile_materials.py 把素材读懂再配镜")
    return {profile.asset_id: profile for profile in profiles}


def detection_config_of(state) -> DetectionConfig | None:
    """把 `config/app.json` 的 `detection` 段交给检测（按字段名过滤，没配就默认）。"""
    values = getattr(state.config, "detection", None)
    if not isinstance(values, dict) or not values:
        return None
    kwargs = {}
    for field in fields(DetectionConfig):
        default = field.default
        if (field.name in values and isinstance(default, (int, float))
                and not isinstance(default, bool)):
            try:
                kwargs[field.name] = type(default)(values[field.name])
            except (TypeError, ValueError):
                pass
    return DetectionConfig(**kwargs) if kwargs else None


def source_of(state, timeline):
    """检测/配镜的输入是源片文件，时间基准也必须是**源片帧率**（不能用 timeline.fps）。"""
    asset_id = str(timeline.base.get("asset_id", ""))
    if not asset_id:
        raise MatchError("这个工程还没指定源片，先选源片再拆分")
    library = state.library_factory([asset_id])
    path = library.path_of(asset_id)
    details = state.probe.details_of(path)
    return path, parse_fps(details.fps), details.frame_count
