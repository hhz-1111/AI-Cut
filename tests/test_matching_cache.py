"""配镜缓存和跨片去重：钱不能重复花，画面不能反复出现。"""

from server.domain.video.match import Pick
from server.domain.video.materials import MaterialProfile
from server.infra.video import reuse
from server.infra.video.matching_cache import cached_chooser


def profile(asset_id: str, content_hash: str = "") -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group="利益点",
                           summary="画面", content_hash=content_hash or asset_id,
                           frames=90)


CANDIDATES = [profile("m1"), profile("m2")]


def fake_chooser(calls: list):
    def choose(script_text, candidates, wanted, used, hint=""):
        calls.append(script_text)
        return [Pick(asset_id=candidates[0].asset_id, why="测试")]
    return choose


class TestPickCache:
    def test_输入没变就不问第二次模型(self, tmp_path):
        calls: list[str] = []
        cache = tmp_path / "picks.json"
        chooser = cached_chooser(fake_chooser(calls), cache,
                                 model="m", prompt_version="1")

        first = chooser("文案", CANDIDATES, 3, {}, "指导")
        second = chooser("文案", CANDIDATES, 3, {}, "指导")

        assert first == second
        assert calls == ["文案"], "第二次应该命中缓存"
        assert chooser.stats == {"hits": 1, "misses": 1}

    def test_候选变了就重算(self, tmp_path):
        calls: list[str] = []
        chooser = cached_chooser(fake_chooser(calls), tmp_path / "picks.json",
                                 model="m", prompt_version="1")

        chooser("文案", CANDIDATES, 3, {}, "指导")
        chooser("文案", CANDIDATES + [profile("m3")], 3, {}, "指导")

        assert len(calls) == 2
        assert chooser.stats["misses"] == 2

    def test_提示词版本变了缓存自动失效(self, tmp_path):
        calls: list[str] = []
        cache = tmp_path / "picks.json"
        cached_chooser(fake_chooser(calls), cache, model="m", prompt_version="1")(
            "文案", CANDIDATES, 3, {}, "指导")
        cached_chooser(fake_chooser(calls), cache, model="m", prompt_version="2")(
            "文案", CANDIDATES, 3, {}, "指导")

        assert len(calls) == 2

    def test_模型换了也重算(self, tmp_path):
        calls: list[str] = []
        cache = tmp_path / "picks.json"
        cached_chooser(fake_chooser(calls), cache, model="a", prompt_version="1")(
            "文案", CANDIDATES, 3, {}, "指导")
        cached_chooser(fake_chooser(calls), cache, model="b", prompt_version="1")(
            "文案", CANDIDATES, 3, {}, "指导")

        assert len(calls) == 2


class TestReuseHistory:
    def test_记录了能读回来(self, tmp_path):
        path = tmp_path / "reuse.json"
        history = reuse.record({}, "v01", {"h1", "h2"})

        reuse.save_history(path, history)
        loaded = reuse.load_history(path)

        assert loaded == {"v01": {"h1", "h2"}}

    def test_别的片子用过的才算避开_自己的历史不算(self):
        history = {"v01": {"h1"}, "v02": {"h2"}}

        assert reuse.avoid_for("v01", history) == {"h2"}

    def test_重跑一条片子会覆盖它自己的记录(self):
        history = reuse.record({"v01": {"h1"}, "v02": {"h2"}}, "v01", {"h3"})

        assert history["v01"] == {"h3"}
        assert history["v02"] == {"h2"}

    def test_没有历史文件就是空表(self, tmp_path):
        assert reuse.load_history(tmp_path / "没有.json") == {}
