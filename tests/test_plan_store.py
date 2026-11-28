"""最近一次方案快照：服务重启后 apply-plan 还能找到方案，不报“配镜任务不在了”。"""

from server.infra.video.plan_cache import _project_key, load_last, remember_last


class TestLastPlan:
    def test_按工程保存和读回(self, tmp_path):
        plan = {"project": "普拉提", "segments": [{"start_frame": 0, "end_frame": 90}]}

        remember_last(tmp_path, "prj_test", plan)

        assert load_last(tmp_path, "prj_test") == plan

    def test_不同工程互不串(self, tmp_path):
        remember_last(tmp_path, "prj_a", {"project": "A"})

        assert load_last(tmp_path, "prj_b") is None

    def test_没有快照就返回空(self, tmp_path):
        assert load_last(tmp_path, "prj_missing") is None

    def test_坏文件不炸(self, tmp_path):
        folder = tmp_path / "last_plans"
        folder.mkdir()
        target = folder / f"{_project_key('prj_bad')}.json"
        target.write_text("not json", encoding="utf-8")

        assert load_last(tmp_path, "prj_bad") is None
