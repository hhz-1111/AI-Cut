"""配镜/打分脚本共用的数据加载：把现成的镜头、分类、文案拼成配镜要的东西。

`test_matching.py` 跑配镜、`score_matching.py` 跑打分，两边**必须用同一套单位、
同一个项目判断、同一份风格卡**，否则分数对不上。所以抽到这里，只写一份。
"""

import json
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.video import Shot, detect_broll_segments  # noqa: E402
from server.domain.video.project import detect_project, is_material  # noqa: E402
from server.domain.video.style import StyleProfile, StyleUnit  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import LocalLibrary  # noqa: E402
from server.infra.video.materials import profiles_from_cache  # noqa: E402
from server.infra.video.script_reader import load_scripts  # noqa: E402

WORKSPACE = ROOT / "workspace"
FPS = Fraction(30, 1)


def loaded(name: str):
    return json.loads((WORKSPACE / name).read_text(encoding="utf-8"))


def load_context() -> dict:
    """一次读全：镜头、分类、空镜标签、标准答案库、口播文案。"""
    context = {key: loaded(name) for key, name in (
        ("shots", "shots.json"), ("classes", "shot_classes.json"),
        ("labels", "scene_labels.json"), ("pairs", "broll_pairs.json"))}
    context["labels"] = context["labels"]["items"]
    context["scripts"] = load_scripts(WORKSPACE / "video_scripts.json")
    return context


def detectors_for(name: str, shots: dict, classes: dict):
    """用现成数据假扮两个探测件，喂给产品自己的编排（不花钱）。"""
    cached = [Shot(start_frame=int(item["start_frame"]), end_frame=int(item["end_frame"]))
              for item in shots[name]]
    labels = {cached[int(index)].start_frame: label
              for index, label in classes[name].items()}

    def detect_shots(video, start_frame, end_frame, fps):
        return [item for item in cached if item.start_frame >= start_frame]

    def classify(video, shot, fps):
        label = labels[shot.start_frame]
        return (label["kind"], label.get("scene", ""))

    return detect_shots, classify


def units_for(name: str, info: dict, shots: dict, classes: dict,
              scene_labels: dict) -> list[StyleUnit]:
    """配镜单元 = 原片的一个个空镜镜头 + 它配的文案 + 原片画面 + 思路标签。

    范围仍用产品自己的规则（该换的区间），只是把每个区间**再按镜头边界切开**。
    """
    detect_shots, classify = detectors_for(name, shots, classes)
    result = detect_broll_segments(str(info["work_copy"]), int(info["frames"]), FPS,
                                   detect_shots, classify)
    cached = [Shot(start_frame=int(item["start_frame"]), end_frame=int(item["end_frame"]))
              for item in shots[name]]
    labels = {cached[int(index)].start_frame: label
              for index, label in classes[name].items()}

    units: list[StyleUnit] = []
    for segment in result.replaceable:
        edges = [segment.start_frame]
        edges += [shot.start_frame for shot in cached
                  if segment.start_frame < shot.start_frame < segment.end_frame]
        edges.append(segment.end_frame)
        for start, end in zip(edges, edges[1:]):
            label = scene_labels.get(f"{name}:{start}", {})
            units.append(StyleUnit(
                scene=str(labels.get(start, {}).get("scene", "")),
                strategy=str(label.get("strategy", "")),
                intents=tuple(label.get("intents") or []),
                frames=end - start, start_frame=start))
    return units


def project_of_film(info: dict, script, config: AppConfig):
    """源片位置优先，其次文案关键词，最后认脸（老样片在库根，只能靠文案）。"""
    location = project_from_path(Path(info["work_copy"]), config.library_dir)
    face = loaded("faces.json").get(info["asset_id"], {}).get("person", "")
    return detect_project("".join(script.spoken), config.projects,
                          face_person=str(face), source_project=location)


def project_from_path(path: Path, library_dir: Path) -> str:
    try:
        relative = path.relative_to(library_dir)
    except ValueError:
        return ""
    parts = relative.parts
    return parts[0] if len(parts) > 2 else ""


def style_of(name: str, units: list[StyleUnit], project_id: str,
             config: AppConfig) -> StyleProfile:
    project = config.projects.by_id(project_id)
    return StyleProfile.from_units(
        name, units, project=project_id,
        teacher="、".join(project.teacher_names) if project else "", fps=float(FPS))


def profiles_of(config: AppConfig):
    """这个库全部空镜素材的画像（位置来自素材库，画面来自缓存）。"""
    library = LocalLibrary.scan(config.library_dir)
    entries = [entry for entry in library.entries()
               if is_material(entry.project, entry.category, config.projects)]
    return profiles_from_cache(entries, config.library_dir.parent / "materials_profile.json")
