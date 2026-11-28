"""时间轴历史：每次保存留快照，能列出来、能恢复成新版本。"""

from server.infra.project import history
from server.infra.project.files import FileProjectRepository


def timeline(text: str) -> dict:
    return {"schema_version": "2.0", "project_id": "", "fps": "30",
            "duration_frames": 30, "canvas": {}, "base": {"text": text},
            "brolls": [], "subtitles": {"enabled": False, "lines": []},
            "audio_tracks": [], "image_overlays": []}


def test_保存后能列历史(tmp_path):
    repository = FileProjectRepository(tmp_path / "projects")
    record = repository.create("片子", timeline("第一版"))
    repository.save_timeline(record.id, timeline("第二版"), record.version)

    rows = history.list_versions(tmp_path / "projects", record.id)

    assert rows[0]["version"] == 2


def test_恢复旧版本会写成新版本(tmp_path):
    from server.infra.project import history

    repository = FileProjectRepository(tmp_path / "projects")
    record = repository.create("片子", timeline("第一版"))
    saved = repository.save_timeline(record.id, timeline("第二版"), record.version)
    old = history.load(tmp_path / "projects", record.id, record.version)

    assert old is not None
    restored = repository.save_timeline(record.id, old, saved.version)
    current = repository.get(record.id)
    assert restored.version == saved.version + 1
    assert current.timeline["base"]["text"] == "第一版"
