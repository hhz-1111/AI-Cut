"""给原片空镜打「思路 / 意图」标签 —— 学习剪辑人思路的第一步。

`workspace/broll_pairs.json` 里已经有"这段文案 ↔ 原片配的画面"，但那是自由文字，
没法统计、也没法跟素材库的画像比较。这一步让文本模型把每个原片空镜归到
**和素材画像同一套词**：
  · strategy：老师本人示范 / 对镜展示身材 / 居家手机跟练 …（见 domain/video/materials）
  · intents：这段画面适合接什么话（久坐酸痛、身材变化…）

只用文字、不发图（画面描述已经有了），一条片子一次调用，很便宜。
结果缓存到 `workspace/scene_labels.json`，重跑只补缺的。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\label_scenes.py          # 只补没标的
    .venv\\Scripts\\python.exe scripts\\label_scenes.py --force  # 全部重标
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.video.project import detect_project  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.video import cache  # noqa: E402
from server.infra.video.scene_labeler import label_units  # noqa: E402

PAIRS = ROOT / "workspace" / "broll_pairs.json"
LABELS = ROOT / "workspace" / "scene_labels.json"
VERSION = "1"


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    if not config.has_vision_key():
        print("没有 MIMO_API_KEY，跑不了")
        return 1

    pairs = json.loads(PAIRS.read_text(encoding="utf-8"))
    done = {} if "--force" in argv else load_labels()
    films = sorted({row["name"] for row in pairs})
    for name in films:
        rows = [row for row in pairs if row["name"] == name]
        missing = [row for row in rows if _key(row) not in done]
        if not missing:
            print(f"{name}: 已有标签 {len(rows)} 条，跳过")
            continue
        guess = detect_project(" ".join(str(row.get("text", "")) for row in rows),
                               config.projects)
        project = config.projects.by_id(guess.project_id) if guess.found else None
        if project is None:
            print(f"{name}: 认不出是哪个项目，跳过（先给 broll_pairs 补项目/关键词）")
            continue
        labels = label_film(name, rows, config.vision_api_key, project)
        done.update({_key(row): label for row, label in zip(rows, labels)})
        save_labels(done)
        print(f"{name}: 标了 {len(rows)} 个空镜")

    report(done, pairs)
    return 0


def label_film(name: str, rows: list[dict], key: str, project) -> list[dict]:
    """一条片子问一次。共用 infra 的提示词；只能用这个项目的分类名。"""
    labels = label_units(key, [(str(row.get("text", "")), str(row.get("scene", "")))
                               for row in rows], project)
    return [{"strategy": label["strategy"], "intents": label["intents"]}
            for label in labels]


def _key(row: dict) -> str:
    return f"{row['name']}:{row['start_frame']}"


def load_labels() -> dict:
    return cache.load(LABELS, VERSION, lambda item: item)


def save_labels(items: dict) -> None:
    cache.save(LABELS, VERSION, items)


def report(done: dict, pairs: list[dict]) -> None:
    counts: dict[str, int] = {}
    for row in pairs:
        label = done.get(_key(row), {})
        counts[label.get("strategy", "（没标）")] = counts.get(
            label.get("strategy", "（没标）"), 0) + 1
    print("\n整批原片空镜的思路分布：")
    for name, count in sorted(counts.items(), key=lambda row: -row[1]):
        print(f"  {name}: {count}")
    print(f"\n落盘：{LABELS.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
