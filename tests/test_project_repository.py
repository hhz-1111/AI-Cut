"""工程仓库的测试。

仓库是 API 的地基：接口再怎么变，工程存得住、版本号管得住这两件事不能错。
所以这里盯的是"数据会不会丢"和"并发改会不会互相覆盖"，不是接口好不好看。
"""

import json

import pytest

from golden.timeline_fixture import timeline_dict as sample_timeline
from server.domain.project import ProjectNotFound, VersionConflict
from server.domain.project.models import timeline_fingerprint
from server.infra.project import FileProjectRepository


@pytest.fixture
def repo(tmp_path) -> FileProjectRepository:
    return FileProjectRepository(tmp_path / "projects")


class TestCreate:
    def test_建一个工程(self, repo):
        record = repo.create("春季女装", sample_timeline())

        assert record.id.startswith("prj_")
        assert record.title == "春季女装"
        assert record.version == 1

    def test_时间轴里的工程号和工程对齐(self, repo):
        """两处 id 不一致的话，导出时会对不上号。"""
        record = repo.create("测试", sample_timeline())

        assert record.timeline["project_id"] == record.id

    def test_标题空的时候给个默认名(self, repo):
        assert repo.create("   ", sample_timeline()).title == "未命名工程"

    def test_标题太长要截断(self, repo):
        record = repo.create("啊" * 200, sample_timeline())

        assert len(record.title) == 60

    def test_落盘了(self, repo):
        record = repo.create("测试", sample_timeline())

        path = repo.root / record.id / "project.json"
        assert path.is_file()
        assert json.loads(path.read_text(encoding="utf-8"))["title"] == "测试"


class TestGetAndList:
    def test_读回来跟存进去一样(self, repo):
        created = repo.create("测试", sample_timeline())

        loaded = repo.get(created.id)

        assert loaded.to_dict() == created.to_dict()

    def test_不存在要说人话(self, repo):
        with pytest.raises(ProjectNotFound) as err:
            repo.get("prj_000000000000")

        assert "不存在" in str(err.value)

    def test_id_乱写不会跑到目录外面(self, repo):
        """id 会拼进路径，必须掐死字符集，不然 ../../ 能读写任意文件。"""
        with pytest.raises(ProjectNotFound):
            repo.get("../../windows/system32")

    def test_列表按最后修改倒序(self, tmp_path):
        """列表页要的是"最近在改的排前面"。

        时钟是注进来的：真实时钟精确到秒，两次操作间隔不到一秒的话
        排序结果就随缘了 —— 那种测试迟早会随机变红。
        """
        counter = {"n": 0}

        def clock() -> str:
            counter["n"] += 1
            return f"2026-01-01T00:00:{counter['n']:02d}+00:00"

        repo = FileProjectRepository(tmp_path / "projects", clock=clock)
        first = repo.create("先建的", sample_timeline())
        second = repo.create("后建的", sample_timeline())
        repo.save_timeline(first.id, sample_timeline(), first.version)

        assert [record.id for record in repo.list_all()] == [first.id, second.id]

    def test_空目录返回空列表(self, repo):
        assert repo.list_all() == []


class TestSaveTimeline:
    def test_存一次版本加一(self, repo):
        record = repo.create("测试", sample_timeline())

        saved = repo.save_timeline(record.id, sample_timeline(), record.version)

        assert saved.version == 2

    def test_改动真的存下去了(self, repo):
        record = repo.create("测试", sample_timeline())
        changed = sample_timeline()
        changed["duration_frames"] = 999
        repo.save_timeline(record.id, changed, record.version)

        assert repo.get(record.id).timeline["duration_frames"] == 999

    def test_版本对不上要报冲突并带上服务端版本(self, repo):
        """两个人同时改，后保存的必须被拦住，不能默默覆盖前一个人的活。"""
        record = repo.create("测试", sample_timeline())
        repo.save_timeline(record.id, sample_timeline(), 1)

        with pytest.raises(VersionConflict) as err:
            repo.save_timeline(record.id, sample_timeline(), 1)

        assert err.value.server_version == 2
        assert "已经被别处改过" in str(err.value)

    def test_冲突之后内容没被改坏(self, repo):
        record = repo.create("测试", sample_timeline())
        repo.save_timeline(record.id, sample_timeline(), 1)

        with pytest.raises(VersionConflict):
            repo.save_timeline(record.id, {"乱写": True}, 1)

        assert repo.get(record.id).timeline["duration_frames"] == 600

    def test_存的时候也把工程号对齐(self, repo):
        record = repo.create("测试", sample_timeline())
        changed = sample_timeline()
        changed["project_id"] = "被人改乱了"
        repo.save_timeline(record.id, changed, record.version)

        assert repo.get(record.id).timeline["project_id"] == record.id

    def test_存不存在的工程要报错(self, repo):
        with pytest.raises(ProjectNotFound):
            repo.save_timeline("prj_000000000000", sample_timeline(), 1)


class TestDelete:
    def test_删掉就找不到了(self, repo):
        record = repo.create("测试", sample_timeline())
        repo.delete(record.id)

        with pytest.raises(ProjectNotFound):
            repo.get(record.id)

    def test_删不存在的要说人话(self, repo):
        with pytest.raises(ProjectNotFound) as err:
            repo.delete("prj_000000000000")

        assert "不存在" in str(err.value)

    def test_删了不影响别的工程(self, repo):
        keep = repo.create("留着", sample_timeline())
        drop = repo.create("删掉", sample_timeline())
        repo.delete(drop.id)

        assert repo.get(keep.id).title == "留着"


class TestRename:
    def test_改名只动标题_不动版本和时间轴(self, repo):
        record = repo.create("旧名字", sample_timeline())

        renamed = repo.rename(record.id, "  新名字  ")

        assert renamed.title == "新名字"
        assert renamed.version == record.version
        assert renamed.timeline == record.timeline
        assert repo.get(record.id).title == "新名字"

    def test_改名不影响到成片复用要看的内容指纹(self, repo):
        record = repo.create("旧名字", sample_timeline())
        before = timeline_fingerprint(record.timeline)

        repo.rename(record.id, "新名字")

        assert timeline_fingerprint(repo.get(record.id).timeline) == before

    def test_改不存在的工程要报错(self, repo):
        with pytest.raises(ProjectNotFound):
            repo.rename("prj_000000000000", "新名字")


class TestTimelineFingerprint:
    def test_键顺序和空白不影响指纹(self):
        first = {"a": 1, "b": {"c": [1, 2]}}
        second = {"b": {"c": [1, 2]}, "a": 1}

        assert timeline_fingerprint(first) == timeline_fingerprint(second)

    def test_内容变了指纹就变(self):
        first = {"duration_frames": 600}
        second = {"duration_frames": 601}

        assert timeline_fingerprint(first) != timeline_fingerprint(second)

    def test_空时间轴也有稳定指纹(self):
        assert timeline_fingerprint({}) == timeline_fingerprint({})


class TestDurability:
    """存储最怕两件事：文件被手改坏、写盘写一半断电。"""

    def test_工程文件坏了要说人话(self, repo):
        record = repo.create("测试", sample_timeline())
        (repo.root / record.id / "project.json").write_text("{ 这不是 json", encoding="utf-8")

        with pytest.raises(ProjectNotFound) as err:
            repo.get(record.id)

        assert "坏了" in str(err.value)

    def test_写盘不留下临时文件(self, repo):
        """先写临时文件再改名是为了断电不留半个坏工程，但临时文件不能留在盘上。"""
        record = repo.create("测试", sample_timeline())

        assert list((repo.root / record.id).glob("*.tmp")) == []

    def test_存多次不留垃圾(self, repo):
        record = repo.create("测试", sample_timeline())
        for _ in range(3):
            record = repo.save_timeline(record.id, sample_timeline(), record.version)

        # 草稿文件夹：本体 + 清单 + 历史快照（2026-11-07 起历史放进工程自己的文件夹）
        assert sorted(path.name for path in (repo.root / record.id).iterdir()) == [
            "history", "manifest.json", "project.json"]
        assert record.version == 4
