"""安装包内置的空镜预设：包里的只读素材按内容哈希播种进用户素材库。

为什么不在安装时直接铺进 `workspace/library`：Inno 的 `onlyifdoesntexist` 只看文件名，
同一内容换个文件名就会被重复铺一份，同名不同内容又永远补不进去。这里按内容判断：

  · 同一个项目里已有相同内容 → 跳过（不重复）
  · 目标文件名被占用但内容不同 → 加 (2)，绝不覆盖用户文件
  · 状态文件记已处理路径，用户删掉的预设不复活

播种在后台线程跑：首次装完要拷 1.2GB 左右，不能挡着界面启动。
"""

import os
import shutil
import threading
from pathlib import Path

from .media import free_path
from .project.json_io import read_json_or, write_json_atomic
from .video.materials import cache_version, content_hash

MANIFEST = "manifest.json"
PRESET_PROFILES = "materials_profile.json"
PROFILE_CACHE = "materials_profile.json"
STATE_FILE = "library_presets_state.json"
SKIP_ENV = "CUT_SKIP_PRESET_SEED"


def start_seed(config) -> threading.Thread | None:
    """有预设包才起后台播种；冒烟/测试可用 CUT_SKIP_PRESET_SEED=1 关掉。"""
    if os.environ.get(SKIP_ENV):
        return None
    presets = Path(getattr(config, "presets_dir", None) or "")
    if not presets.is_dir() or not (presets / MANIFEST).is_file():
        return None
    thread = threading.Thread(target=seed_presets, args=(config,),
                              name="preset-seed", daemon=True)
    thread.start()
    return thread


def seed_presets(config) -> dict:
    """把预设库里还没处理过的文件补进用户素材库，返回计数（给日志/测试用）。"""
    presets_dir = Path(config.presets_dir)
    library_dir = Path(config.library_dir)
    workspace = Path(config.workspace_dir)
    items = _manifest_items(presets_dir)
    state_path = workspace / STATE_FILE
    done = _done_paths(read_json_or(state_path, {}))
    index = _user_index(library_dir)
    counts = {"added": 0, "skipped": 0, "duplicates": 0, "missing": 0}
    for item in items:
        rel = str(item.get("path") or "").replace("\\", "/").strip("/")
        if not rel or rel in done:
            continue
        outcome = _seed_one(presets_dir, library_dir, rel, item, index)
        done[rel] = outcome
        counts[outcome] = counts.get(outcome, 0) + 1
    _merge_profiles(workspace / PROFILE_CACHE, presets_dir / PRESET_PROFILES)
    write_json_atomic(state_path, {"done": done})
    return counts


def _seed_one(presets_dir: Path, library_dir: Path, rel: str, item: dict,
              index: dict) -> str:
    source = presets_dir / "library" / rel
    digest = str(item.get("sha256") or "")
    size = int(item.get("size") or 0)
    if not source.is_file() or not digest:
        return "missing"
    project = rel.split("/", 1)[0]
    target = library_dir / rel
    if target.is_file():
        if _same_content(target, digest, size):
            return "skipped"
        if _duplicate(index, project, size, digest):
            return "duplicates"
        target = free_path(target.parent, target.name)
    else:
        if _duplicate(index, project, size, digest):
            return "duplicates"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    index.setdefault((project, size), []).append((target, digest))
    return "added"


def _manifest_items(presets_dir: Path) -> list[dict]:
    manifest = read_json_or(presets_dir / MANIFEST, {})
    items = manifest.get("items") if isinstance(manifest, dict) else None
    return [item for item in items or [] if isinstance(item, dict)]


def _done_paths(state) -> dict[str, str]:
    done = state.get("done") if isinstance(state, dict) else None
    return dict(done) if isinstance(done, dict) else {}


def _user_index(library_dir: Path) -> dict:
    """(项目, 大小) → [(路径, sha256 或 None)]；哈希按需算，别一开机就全库读一遍。"""
    index: dict = {}
    for path in library_dir.rglob("*"):
        if not path.is_file():
            continue
        parts = path.relative_to(library_dir).parts
        if not parts:
            continue
        project = parts[0]
        index.setdefault((project, path.stat().st_size), []).append((path, None))
    return index


def _duplicate(index: dict, project: str, size: int, digest: str) -> bool:
    for path, known in index.get((project, size), []):
        if known == digest or (known is None and _hash(path) == digest):
            return True
    return False


def _same_content(path: Path, digest: str, size: int) -> bool:
    return path.stat().st_size == size and _hash(path) == digest


def _hash(path: Path) -> str:
    try:
        return content_hash(path)
    except OSError:
        return ""


def _merge_profiles(user_file: Path, preset_file: Path) -> None:
    """预设素材的 AI 画像一起补上，否则进了库也进不了配镜候选。

    运行时缓存是 `{"version": "<口径|模型|抽帧宽度>", "items": {hash: 画像}}`
    （见 infra/video/materials.py 的 cache_version）。用户文件版本对不上时，
    运行时本来就整份作废，这里按当前版本重建，不把老结果混进来。
    """
    presets = read_json_or(preset_file, {})
    if not isinstance(presets, dict) or not presets:
        return
    version = cache_version()
    user = read_json_or(user_file, {})
    if (not isinstance(user, dict)
            or str(user.get("version", "")) != version
            or not isinstance(user.get("items"), dict)):
        write_json_atomic(user_file, {"version": version, "items": presets})
        return
    items = user["items"]
    missing = {key: value for key, value in presets.items() if key not in items}
    if missing:
        items.update(missing)
        write_json_atomic(user_file, {"version": version, "items": items})
