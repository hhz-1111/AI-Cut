"""数字人形象封面：从成片截帧，存本地。"""

import hashlib
from pathlib import Path

from ..infra.digital_human.cover import CoverError, capture_cover
from ..infra.project.json_io import read_json_or, write_json_atomic

COVERS_FILE = "avatar_covers.json"
AVATAR_DIR = "avatars"


def cover_map(root: Path) -> dict:
    data = read_json_or(Path(root) / COVERS_FILE, {})
    return data if isinstance(data, dict) else {}


def cover_path(root: Path, avatar_id: str) -> Path | None:
    name = str(cover_map(root).get(str(avatar_id)) or "")
    if not name:
        return None
    path = Path(root) / AVATAR_DIR / name
    return path if path.is_file() else None


def capture_avatar_cover(root: Path, task: dict) -> None:
    """生成成功后自动截封面；截失败不影响成片，下次再补。"""
    avatar_id = str(task.get("avatar_id") or "")
    video = Path(str(task.get("video_path") or ""))
    if not avatar_id or not video.is_file() or cover_path(root, avatar_id):
        return
    target = Path(root) / AVATAR_DIR / f"{hashlib.sha256(avatar_id.encode()).hexdigest()[:16]}.jpg"
    try:
        capture_cover(video, target)
    except CoverError:
        return
    covers = cover_map(root)
    covers[avatar_id] = target.name
    write_json_atomic(Path(root) / COVERS_FILE, covers)
