"""段渲染缓存清理：超上限删最久没用的，不碰主成片/工程 JSON。"""

import os
import time

from server.infra.render.segment_cache import prune_segment_cache


def _make(root, name, size, mtime):
    folder = root / "prj" / "output" / "work" / name
    folder.mkdir(parents=True)
    (folder / "output.mp4").write_bytes(b"x" * size)
    os.utime(folder, (mtime, mtime))
    return folder


def test_超过上限删最久没用的(tmp_path):
    now = time.time()
    old = _make(tmp_path, "seg_1_2", 700 * 1024, now - 100)
    new = _make(tmp_path, "seg_3_4", 700 * 1024, now)

    result = prune_segment_cache(tmp_path, max_mb=1)

    assert not old.exists()
    assert new.exists()
    assert result["removed"] == 1
    assert result["remaining_bytes"] <= 1024 * 1024


def test_不超上限不删(tmp_path):
    folder = _make(tmp_path, "seg_1_2", 100 * 1024, time.time())

    result = prune_segment_cache(tmp_path, max_mb=10)

    assert folder.exists()
    assert result["removed"] == 0
