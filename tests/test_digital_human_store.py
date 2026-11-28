"""数字人任务存储：新建/更新/删除、重启可读、生成队列、坏文件报错。"""

import json
from datetime import datetime, timedelta

import pytest

import server.infra.digital_human.store as store_module
from server.infra.digital_human.store import (
    DigitalHumanTaskStore,
    TaskNotFoundError,
    TaskQueueFullError,
    TaskStoreError,
)

HEX = "0123456789abcdef"


@pytest.fixture
def root(tmp_path):
    return tmp_path / "digital_human"


@pytest.fixture
def store(root):
    return DigitalHumanTaskStore(root)


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_新建任务写盘_默认字段和UTC时间(store, root):
    task = store.create("第一条", "text", text="这是一段口播", avatar_id="av_1",
                        avatar_title="形象A")

    assert len(task["id"]) == 32 and all(char in HEX for char in task["id"])
    assert task["title"] == "第一条"
    assert task["mode"] == "text"
    assert task["status"] == "draft"
    assert task["voice_source"] == "hifly"
    assert task["audio_status"] == "none"
    assert task["audio_params"] == {}
    assert task["hifly_task_id"] == ""
    assert task["error"] == ""

    saved = _read_json(root / task["id"] / "task.json")
    assert saved["text"] == "这是一段口播"
    index = _read_json(root / "index.json")
    assert index["active_task_id"] is None
    assert [row["id"] for row in index["tasks"]] == [task["id"]]

    created = datetime.fromisoformat(task["created_at"])
    assert created.utcoffset() == timedelta(0)


def test_列表新任务在前_空目录回空列表(root):
    assert DigitalHumanTaskStore(root).list_tasks() == []

    store = DigitalHumanTaskStore(root)
    first = store.create("一", "text")
    second = store.create("二", "audio")

    assert [row["id"] for row in store.list_tasks()] == [second["id"], first["id"]]


def test_get_不存在回None_非法id不碰路径(store):
    assert store.get("") is None
    assert store.get("../task.json") is None
    assert store.get("f" * 32) is None


def test_更新字段_刷新更新时间_创建时间和id不变(store, root, monkeypatch):
    monkeypatch.setattr(store_module, "_now", lambda: "2026-11-16T00:00:00+00:00")
    task = store.create("旧标题", "text", text="旧文案")

    monkeypatch.setattr(store_module, "_now", lambda: "2026-11-16T00:05:00+00:00")
    updated = store.update(task["id"], title="新标题", status="generating",
                           text="新文案", audio_params={"speed": 1.1})

    assert updated["id"] == task["id"]
    assert updated["created_at"] == "2026-11-16T00:00:00+00:00"
    assert updated["updated_at"] == "2026-11-16T00:05:00+00:00"
    assert updated["status"] == "generating"
    assert updated["audio_params"] == {"speed": 1.1}
    assert _read_json(root / task["id"] / "task.json")["title"] == "新标题"
    assert _read_json(root / "index.json")["tasks"][0]["title"] == "新标题"
    assert store.get(task["id"]) == updated


def test_重启后任务和当前生成位都还在(root):
    first = DigitalHumanTaskStore(root)
    task = first.create("重启测试", "text")
    first.queue_generation(task["id"])

    reopened = DigitalHumanTaskStore(root)
    assert [row["id"] for row in reopened.list_tasks()] == [task["id"]]
    assert reopened.get(task["id"])["title"] == "重启测试"
    assert reopened.active_task_id() == task["id"]

    reopened.release_generation(task["id"])
    assert DigitalHumanTaskStore(root).active_task_id() is None


def test_队列_已有任务在生成时下一条排队(store):
    first = store.create("第一条", "text")
    second = store.create("第二条", "text")

    assert store.queue_generation(first["id"]) == ("generating", 0)
    assert store.queue_generation(first["id"]) == ("generating", 0)  # 幂等
    assert store.queue_generation(second["id"]) == ("queued", 1)
    assert store.queue_generation(second["id"]) == ("queued", 1)  # 幂等
    assert store.active_task_id() == first["id"]
    assert store.get(second["id"])["status"] == "queued"

    store.release_generation(first["id"])
    next_task = store.next_queued()
    assert next_task is not None and next_task["id"] == second["id"]
    assert store.active_task_id() == second["id"]
    assert store.get(second["id"])["status"] == "generating"


def test_队列最多10条_第11条报中文错误(store):
    tasks = [store.create(f"任务{i}", "text") for i in range(12)]
    assert store.queue_generation(tasks[0]["id"]) == ("generating", 0)
    for index, task in enumerate(tasks[1:11], start=1):
        assert store.queue_generation(task["id"]) == ("queued", index)
    with pytest.raises(TaskQueueFullError, match="最多同时排队 10 条"):
        store.queue_generation(tasks[11]["id"])


def test_释放别的任务不改变当前生成位(store):
    first = store.create("一", "text")
    second = store.create("二", "text")
    store.queue_generation(first["id"])

    assert store.release_generation(second["id"]) is False
    assert store.active_task_id() == first["id"]

    assert store.release_generation(first["id"]) is True
    assert store.active_task_id() is None
    assert store.release_generation(first["id"]) is False


def test_set_active_指定和清空_不存在报中文错误(store):
    task = store.create("一", "text")

    store.set_active(task["id"])
    assert store.active_task_id() == task["id"]

    store.set_active(None)
    assert store.active_task_id() is None

    with pytest.raises(TaskNotFoundError):
        store.set_active("f" * 32)


def test_删除任务_目录索引和单飞锁一起清(root, store):
    task = store.create("要删的", "audio")
    keep = store.create("留下的", "text")
    folder = root / task["id"]
    (folder / "audio.mp3").write_bytes(b"fake")
    (folder / "source.mp4").write_bytes(b"fake")
    store.queue_generation(task["id"])
    assert store.active_task_id() == task["id"]

    assert store.delete(task["id"]) is True
    assert not folder.exists()
    assert store.get(task["id"]) is None
    assert [row["id"] for row in store.list_tasks()] == [keep["id"]]
    assert store.active_task_id() is None

    assert store.delete(task["id"]) is False
    assert store.delete("../x") is False


def test_索引坏了_列表报中文错误_单任务还能读(root, store):
    task = store.create("一", "text")
    (root / "index.json").write_text("{不是 JSON", encoding="utf-8")

    with pytest.raises(TaskStoreError) as excinfo:
        store.list_tasks()

    message = str(excinfo.value)
    assert "index.json" in message and "JSON" in message
    assert store.get(task["id"])["title"] == "一"


def test_任务文件坏了_读取报中文错误_列表不受影响(root, store):
    task = store.create("一", "text")
    (root / task["id"] / "task.json").write_text("{", encoding="utf-8")

    with pytest.raises(TaskStoreError) as excinfo:
        store.get(task["id"])

    assert "task.json" in str(excinfo.value)
    assert len(store.list_tasks()) == 1


def test_未知字段原样保存_方便前后端一起加字段(store):
    task = store.create("一", "text", progress=30, message="准备中")

    assert task["progress"] == 30
    assert task["message"] == "准备中"

    updated = store.update(task["id"], progress=60)
    assert updated["progress"] == 60
    assert updated["message"] == "准备中"


def test_音频驱动任务_空标题兜底_fish字段可存(store):
    task = store.create("", "audio", voice_source="fish", fish_voice_id="fv_1",
                        fish_voice_title="我的音色", audio_status="generating")

    assert task["title"] == "未命名数字人任务"
    assert task["voice_source"] == "fish"
    assert task["fish_voice_id"] == "fv_1"
    assert task["fish_voice_title"] == "我的音色"
    assert task["audio_status"] == "generating"


def test_参数校验报中文错误(store):
    with pytest.raises(TaskStoreError, match="mode"):
        store.create("一", "video")
    with pytest.raises(TaskStoreError, match="voice_source"):
        store.create("一", "text", voice_source="azure")
    with pytest.raises(TaskStoreError, match="audio_params"):
        store.create("一", "text", audio_params="speed=1")

    task = store.create("一", "text")
    with pytest.raises(TaskStoreError, match="voice_source"):
        store.update(task["id"], voice_source="azure")
    with pytest.raises(TaskStoreError, match="id"):
        store.update(task["id"], id="x" * 32)
    with pytest.raises(TaskStoreError, match="created_at"):
        store.update(task["id"], created_at="2020-01-01T00:00:00+00:00")


def test_不存在任务的操作报错(store):
    with pytest.raises(TaskNotFoundError):
        store.update("f" * 32, title="x")
    with pytest.raises(TaskNotFoundError):
        store.queue_generation("f" * 32)
    with pytest.raises(TaskNotFoundError):
        store.queue_generation("../bad")
