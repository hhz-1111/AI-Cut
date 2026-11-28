"""把原片的空镜思路学出来：每条片子一张"剪辑风格卡"，落盘 + 出一份人看的文档。

数据来源全是现成的：
  · workspace/broll_pairs.json   每条空镜配的是哪句话、原片画面是什么
  · workspace/scene_labels.json  脚本 label_scenes.py 打的 strategy/intents 标签
  · workspace/video_scripts.json 用来认这条片子是哪个项目（文案关键词）
**不花一分钱 API。**

跑法：.venv\\Scripts\\python.exe scripts/learn_styles.py
输出：workspace/style_profiles.json（给程序用）+ docs/BROLL_STYLES.md（给人看）
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.video.project import detect_project  # noqa: E402
from server.domain.video.style import StyleProfile, StyleUnit, style_distance  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.video.script_reader import load_scripts  # noqa: E402

WORKSPACE = ROOT / "workspace"
DOC = ROOT / "docs" / "BROLL_STYLES.md"
FPS = 30.0


def loaded(name: str) -> dict | list:
    return json.loads((WORKSPACE / name).read_text(encoding="utf-8"))


def build_profiles(config: AppConfig) -> dict[str, StyleProfile]:
    pairs = loaded("broll_pairs.json")
    labels = loaded("scene_labels.json")["items"]
    scripts = load_scripts(WORKSPACE / "video_scripts.json")
    samples = {item["id"]: item for item in loaded("samples.json")["samples"]}
    faces = loaded("faces.json") if (WORKSPACE / "faces.json").is_file() else {}

    profiles: dict[str, StyleProfile] = {}
    for name in sorted({row["name"] for row in pairs}):
        rows = [row for row in pairs if row["name"] == name]
        script = scripts[samples[name]["asset_id"]]
        face = str(faces.get(samples[name]["asset_id"], {}).get("person", ""))
        guess = detect_project("".join(script.spoken), config.projects,
                               face_person=face,
                               source_project=project_from_source(samples[name]))
        teacher = config.projects.by_id(guess.project_id) if guess.found else None
        units = [unit_of(row, labels) for row in rows if row.get("scene")]
        profiles[name] = StyleProfile.from_units(
            name, units, project=guess.project_id,
            teacher="、".join(teacher.teacher_names) if teacher else "", fps=FPS)
    return profiles


def project_from_source(info: dict) -> str:
    """源片放在项目文件夹里时，位置直接给出项目；老的样片在库根，返回空。"""
    relative = Path(info["work_copy"]).relative_to(WORKSPACE / "library")
    parts = relative.parts
    return parts[0] if len(parts) > 2 else ""


def unit_of(row: dict, labels: dict) -> StyleUnit:
    label = labels.get(f"{row['name']}:{row['start_frame']}", {})
    return StyleUnit(text=str(row.get("text", "")), scene=str(row.get("scene", "")),
                     strategy=str(label.get("strategy", "")),
                     intents=tuple(label.get("intents") or []),
                     frames=int(row["end_frame"]) - int(row["start_frame"]),
                     start_frame=int(row["start_frame"]))


def main() -> int:
    config = AppConfig.load(ROOT)
    profiles = build_profiles(config)
    (WORKSPACE / "style_profiles.json").write_text(
        json.dumps({name: profile.to_dict() for name, profile in profiles.items()},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    DOC.write_text(render_doc(profiles), encoding="utf-8")

    print(f"学会 {len(profiles)} 条片子的空镜思路 → {DOC.relative_to(ROOT)}")
    for name, profile in profiles.items():
        print(f"  {name}（{profile.project or '不限'}）：{profile.brief()}")
    print("\n不同剪辑人的思路差多远（0 = 一样，1 = 完全不重合）：")
    for line in distance_lines(profiles):
        print(f"  {line}")
    return 0


def distance_lines(profiles: dict[str, StyleProfile]) -> list[str]:
    names = list(profiles)
    lines: list[str] = []
    for index, first in enumerate(names):
        for second in names[index + 1:]:
            distance = style_distance(profiles[first], profiles[second])
            if distance > 0:
                lines.append(f"{first} vs {second}：{distance:.2f}")
    return lines


def render_doc(profiles: dict[str, StyleProfile]) -> str:
    lines = [
        "# 原片空镜思路（剪辑风格卡）",
        "",
        "> 从原片自己的空镜里学出来的，不是编的。数据：`workspace/broll_pairs.json`",
        "> + `workspace/scene_labels.json`。重新生成：`.venv\\Scripts\\python.exe scripts/learn_styles.py`",
        ">",
        "> 用途：配镜时先看这条片子的剪辑人爱用什么画面，再从素材库里挑**同思路**的；",
        "> 没有同思路的，才退回按文案语义挑。",
        "",
    ]
    for name, profile in profiles.items():
        lines += [f"## {name}（{profile.project or '不限'} · 老师 {profile.teacher or '不限'}）", "",
                  profile.brief(), "",
                  "| 思路 | 次数 |", "| --- | --- |"]
        lines += [f"| {strategy} | {count} |" for strategy, count in profile.strategy_counts]
        lines += ["", "| 时间 | 文案 | 原片画面 | 思路 | 适合配 |", "| --- | --- | --- | --- | --- |"]
        for unit in units_in(profile.film):
            lines.append(f"| {unit.start_frame / FPS:.1f}s | {unit.text[:40]} | "
                         f"{unit.scene[:40]} | {unit.strategy} | {'、'.join(unit.intents)} |")
        lines.append("")
    lines += ["## 剪辑人之间的差别", "", "同一条文案在不同片子里配的画面不一样 —— 下面的距离就是证据。", ""]
    lines += [f"- {line}" for line in distance_lines(profiles)]
    return "\n".join(lines) + "\n"


def units_in(name: str) -> list[StyleUnit]:
    """给文档用：重新从两个缓存里拼出这条片子的单位列表。

    跳过"没描述"的镜头 —— 产品检测链路不把这类镜头算作配镜单元，
    两边口径要对齐。
    """
    pairs = [row for row in loaded("broll_pairs.json")
             if row["name"] == name and row.get("scene")]
    labels = loaded("scene_labels.json")["items"]
    return [unit_of(row, labels) for row in pairs]


if __name__ == "__main__":
    raise SystemExit(main())
