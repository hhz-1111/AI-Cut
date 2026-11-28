"""检查「配置里的项目」和「素材库里的文件夹」对不对得上 —— 加新项目后先跑这个。

跑法：.venv\\Scripts\\python.exe scripts/check_projects.py

它只读不写。会告诉你：
  · 配了但库里没有的项目/分类
  · 库里有但没登记的项目/分类（这些不会被当空镜）
  · 没配 keywords（文案认不出方向）、没配 teacher_categories（认脸兜底用不了）
  · 哪个项目还没有可用空镜素材

改配置：`config/projects.json`。加新项目的步骤见 `docs/MATCHING.md` 第一节。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from server.domain.video.project import is_material  # noqa: E402
from server.domain.video.project_audit import audit_projects  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import LocalLibrary  # noqa: E402


def main() -> int:
    config = AppConfig.load(ROOT)
    library = LocalLibrary.scan(config.library_dir)
    entries = library.entries()
    locations = [(entry.project, entry.category) for entry in entries]
    issues = audit_projects(locations, config.projects)

    print(f"素材库：{config.library_dir}")
    print_summary(entries, config)
    errors = [issue for issue in issues if issue.level == "error"]
    warnings = [issue for issue in issues if issue.level != "error"]
    for issue in warnings:
        print(f"  · 待办：{issue.message}")
    for issue in errors:
        print(f"  · 要改：{issue.message}")
    if not errors:
        print("\n没有会被浪费的文件，可以照常跑配镜。")
        return 0
    print(f"\n有 {len(errors)} 处不匹配会让文件白放，先改配置。")
    return 1


def print_summary(entries, config: AppConfig) -> None:
    """每个项目多少空镜素材、多少源片、分类齐不齐。"""
    rows: dict[str, dict] = {}
    for entry in entries:
        stats = rows.setdefault(entry.project or "(库根)", {"material": 0, "source": 0})
        if is_material(entry.project, entry.category, config.projects):
            stats["material"] += 1
        else:
            stats["source"] += 1
    for name, stats in sorted(rows.items()):
        project = config.projects.by_id(name)
        categories = f"｜分类 {len(project.categories)} 个" if project else ""
        print(f"  {name}: 空镜 {stats['material']} 个，源片/其他 {stats['source']} 个{categories}")
    configured = set(config.projects.ids) - set(rows)
    if configured:
        print(f"  （配置了但库里还没有：{'、'.join(sorted(configured))}）")


if __name__ == "__main__":
    raise SystemExit(main())
