"""工程时间轴的历史快照：每次保存留一份，只保留最近 50 份或 30 天。

为什么放 infra：快照是文件存储细节，domain 不需要知道。
恢复的语义是"把旧内容写成一个新版本"，版本号只增不减，避免乐观锁冲突。

**prune 节流**（2026-11-13，增量编辑 Step 1）：以前每保存一次就 glob+stat 50 个文件
（实测 ~1.5ms，占保存耗时 35%）。现在每个工程最多每 10 秒扫一次；文件数超过硬上限
（KEEP_VERSIONS+10=60）时立刻扫。保留语义不变：正常最多比 KEEP_VERSIONS 多留十来份，
最旧的/超过 30 天的在下次 prune 时删掉。
"""

import json
import threading
import time
from pathlib import Path

KEEP_VERSIONS = 50
MAX_AGE_SEC = 30 * 24 * 3600
#: 两次 prune 的最小间隔：正常保存只写快照，不扫目录
PRUNE_INTERVAL_SEC = 10.0
#: 硬上限：比 KEEP_VERSIONS 多出这么多份时立刻 prune（不用等间隔）
PRUNE_HARD_LIMIT = 60

_LOCK = threading.Lock()
_LAST_PRUNE: dict[Path, float] = {}
_SINCE_PRUNE: dict[Path, int] = {}


def record(projects_dir, project_id: str, version: int, timeline: dict) -> None:
    folder = _folder(projects_dir, project_id)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{version:06d}.json"
    target.write_text(json.dumps({"version": version, "saved_at": _now(),
                                  "timeline": timeline}, ensure_ascii=False),
                      encoding="utf-8")
    _prune_throttled(folder)


def list_versions(projects_dir, project_id: str, limit: int = 10) -> list[dict]:
    folder = _folder(projects_dir, project_id)
    if not folder.is_dir():
        return []
    rows = []
    for path in sorted(folder.glob("*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        rows.append({"version": int(data.get("version", 0)),
                     "saved_at": data.get("saved_at", "")})
        if len(rows) >= limit:
            break
    return rows


def load(projects_dir, project_id: str, version: int) -> dict | None:
    path = _folder(projects_dir, project_id) / f"{version:06d}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    timeline = data.get("timeline")
    return dict(timeline) if isinstance(timeline, dict) else None


def reset_throttle() -> None:
    """测试/换进程用：清掉"上次 prune 时间"（下次保存恢复每版都扫的旧行为）。"""
    with _LOCK:
        _LAST_PRUNE.clear()
        _SINCE_PRUNE.clear()


def _prune_throttled(folder: Path) -> None:
    """到点/超硬上限才扫目录；其余情况只记一笔，省掉 50 次 stat。"""
    now = time.monotonic()
    with _LOCK:
        pending = _SINCE_PRUNE.get(folder, 0) + 1
        last = _LAST_PRUNE.get(folder)
        due = last is None or now - last >= PRUNE_INTERVAL_SEC
        overflow = pending > PRUNE_HARD_LIMIT - KEEP_VERSIONS
        if not (due or overflow):
            _SINCE_PRUNE[folder] = pending
            return
        _LAST_PRUNE[folder] = now
        _SINCE_PRUNE[folder] = 0
        _prune(folder)


def _folder(projects_dir, project_id: str) -> Path:
    """历史快照放工程自己的草稿文件夹里（2026-11-07 起，不再放外面）。"""
    from .layout import history_dir

    return history_dir(projects_dir, project_id)


def _prune(folder: Path) -> None:
    paths = sorted(folder.glob("*.json"), reverse=True)
    cutoff = time.time() - MAX_AGE_SEC
    for index, path in enumerate(paths):
        too_many = index >= KEEP_VERSIONS
        too_old = path.stat().st_mtime < cutoff
        if too_many or too_old:
            path.unlink(missing_ok=True)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
