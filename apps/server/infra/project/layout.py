"""工程草稿的磁盘布局：每个工程一个文件夹，历史/成片/清单都放进去。

2026-11-07 用户选了"方案 C"：像剪映草稿一样，一个工程一个目录，整包能搬走；
分析缓存仍然是全局内容寻址的（靠 manifest 记引用，删工程时按引用清理）。

布局：

```
workspace/projects/<工程 id>/        ← 草稿文件夹（目录名沿用 projects，老安装不用迁根目录）
├─ project.json                      ← 工程本体（时间轴/版本/状态/成片元数据）
├─ manifest.json                     ← 草稿清单：源片、素材、缓存引用、成片信息
├─ history/000001.json…              ← 每次保存的历史快照
└─ output/output.mp4                 ← 成片和渲染工作目录
```

老布局里 `history/<id>/` 和 `output/<id>/` 是工程文件夹的兄弟目录；启动时会自动搬进来
（见 `migrate_layout`），重复执行不会坏。
"""

import shutil
from pathlib import Path

PROJECT_FILE = "project.json"
MANIFEST_FILE = "manifest.json"
HISTORY_DIRNAME = "history"
OUTPUT_DIRNAME = "output"


def draft_dir(projects_dir, project_id: str) -> Path:
    """一个工程的草稿文件夹。"""
    return Path(projects_dir) / project_id


def project_file(projects_dir, project_id: str) -> Path:
    return draft_dir(projects_dir, project_id) / PROJECT_FILE


def manifest_file(projects_dir, project_id: str) -> Path:
    return draft_dir(projects_dir, project_id) / MANIFEST_FILE


def history_dir(projects_dir, project_id: str) -> Path:
    return draft_dir(projects_dir, project_id) / HISTORY_DIRNAME


def output_dir(projects_dir, project_id: str) -> Path:
    """成片和 ffmpeg 工作目录。**不是** config.output_dir —— 那个是"默认导出目的地"。"""
    return draft_dir(projects_dir, project_id) / OUTPUT_DIRNAME


def migrate_layout(projects_dir, legacy_output_root) -> list[str]:
    """把老布局的历史/成片搬进草稿文件夹；返回搬过的工程 id。

    · 老历史：`<projects_dir 的上一级>/history/<id>/`
    · 老成片：`<legacy_output_root>/<id>/`
    都是"目标不存在才整体搬、存在就把缺的文件补进去"，可以重复跑。
    """
    root = Path(projects_dir)
    if not root.is_dir():
        return []
    legacy_history = root.parent / "history"
    legacy_output = Path(legacy_output_root)
    moved: list[str] = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or not (folder / PROJECT_FILE).is_file():
            continue
        project_id = folder.name
        did = _move_into(legacy_history / project_id, folder / HISTORY_DIRNAME)
        if str(legacy_output.resolve()) != str(root.resolve()):
            did = _move_into(legacy_output / project_id, folder / OUTPUT_DIRNAME) or did
        if did:
            moved.append(project_id)
    _remove_empty(legacy_history)
    return moved


def _move_into(source: Path, target: Path) -> bool:
    """source 搬进 target；两边都有时把 source 里 target 没有的条目挪过去。"""
    if not source.is_dir():
        return False
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        return True
    moved = False
    for item in source.iterdir():
        destination = target / item.name
        if destination.exists():
            continue
        shutil.move(str(item), str(destination))
        moved = True
    _remove_empty(source)
    return moved


def _remove_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass
