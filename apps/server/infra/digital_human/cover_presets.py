"""安装包内置的数字人封面：只读预设合并进用户的 `workspace/digital_human`。

为什么不在安装时直接铺：Inno 对 `workspace` 只 `onlyifdoesntexist`，老用户的
`avatar_covers.json` 已存在就整份跳过，jpg 会变成孤儿。这里按 avatar_id 合并：
  · 只补用户没有的映射，不覆盖用户自己截的封面
  · 目标 jpg 已存在就不拷（用户自截的封面可能同名，绝不能盖掉）
  · 状态文件记已合并版本，用户删掉的封面不会被下次启动复活
"""

import shutil
from pathlib import Path

from ..project.json_io import read_json_or, write_json_atomic

PRESETS_FILE = "covers.json"
AVATAR_DIR = "avatars"
COVERS_FILE = "avatar_covers.json"
STATE_FILE = "preset_covers.json"


def merge_cover_presets(presets_dir, root) -> int:
    """补上预设里有、用户没有的封面，返回新增的映射条数。"""
    if not presets_dir:
        return 0
    presets_dir = Path(presets_dir)
    root = Path(root)
    payload = read_json_or(presets_dir / PRESETS_FILE, {})
    covers = payload.get("covers") if isinstance(payload, dict) else None
    if not isinstance(covers, dict) or not covers:
        return 0
    version = str(payload.get("version") or "")
    state = read_json_or(root / STATE_FILE, {})
    if version and isinstance(state, dict) and state.get("version") == version:
        return 0
    user = read_json_or(root / COVERS_FILE, {})
    user = user if isinstance(user, dict) else {}
    added = _merge_entries(presets_dir, root, covers, user)
    if added:
        write_json_atomic(root / COVERS_FILE, user)
    if version:
        write_json_atomic(root / STATE_FILE, {"version": version})
    return added


def _merge_entries(presets_dir: Path, root: Path, covers: dict, user: dict) -> int:
    added = 0
    for avatar_id, name in covers.items():
        name = str(name or "")
        source = presets_dir / AVATAR_DIR / name
        if not name or not source.is_file():
            continue
        _copy_avatar(source, root / AVATAR_DIR / name)
        if str(avatar_id) not in user:
            user[str(avatar_id)] = name
            added += 1
    return added


def _copy_avatar(source: Path, target: Path) -> None:
    if target.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
