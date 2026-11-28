"""配镜阶段耗时指标（infra/video/analysis_metrics.py）的测试。

盯三件事：指标真的落盘且字段够用、并发打点不丢数、关掉开关/没有 workspace 时不炸。
这里不测具体阶段名 —— 那是 pipeline 的事，改了阶段名不该让这个文件变红。
"""

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from server.infra.video import analysis_metrics
from server.infra.video.analysis_metrics import AnalysisTrace


def _state(workspace: Path, *, queue_sec: float | None = None) -> SimpleNamespace:
    config = SimpleNamespace(library_dir=workspace / "library")
    jobs = SimpleNamespace(find_running=lambda *args, **kwargs: (
        SimpleNamespace(created_at=time.time() - queue_sec) if queue_sec is not None else None))
    return SimpleNamespace(config=config, jobs=jobs)


def _lines(workspace: Path) -> list[dict]:
    path = workspace / analysis_metrics.METRICS_NAME
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class TestWrite:
    def test_一条分析写一行(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        trace.asset_id = "上传/a"

        with trace.stage("检测"):
            time.sleep(0.005)
        trace.count("shots", 3)
        plan = {"segments": [1, 2], "timings": {"旧字段": 1.0}}
        record = trace.finish(plan)

        lines = _lines(tmp_path)
        assert len(lines) == 1
        assert lines[0]["project_id"] == "prj_test"
        assert lines[0]["asset_id"] == "上传/a"
        assert lines[0]["timings"]["检测"] >= 0.004
        assert lines[0]["counts"]["shots"] == 3
        assert lines[0]["segments"] == 2
        assert lines[0]["total_sec"] >= 0.004
        assert record["run_id"] == lines[0]["run_id"]

    def test_plan_里加_timings_和_counts_且不动旧字段(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        trace.count("shots", 1)
        with trace.stage("读工程"):
            pass
        plan = {"segments": [], "elapsed_sec": 2.0, "timings": {"旧字段": 1.0}}

        trace.finish(plan)

        assert plan["elapsed_sec"] == 2.0
        assert plan["segments"] == []
        assert plan["timings"]["读工程"] >= 0.0
        assert plan["analysis_counts"]["shots"] == 1

    def test_不记密钥也不记大数组(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        trace.count("shots", 2)
        trace.finish()

        text = (tmp_path / analysis_metrics.METRICS_NAME).read_text(encoding="utf-8")
        record = json.loads(text)

        assert not [key for key in record if "key" in key.lower()]
        assert all(not isinstance(value, list) for value in record.values())
        assert {"project_id", "asset_id", "timings", "counts", "total_sec"} <= set(record)
        assert len(text) < 2000

    def test_开关关掉就不落盘(self, tmp_path, monkeypatch):
        monkeypatch.setenv(analysis_metrics.ENV_SWITCH, "0")
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        with trace.stage("检测"):
            pass

        trace.finish({"segments": []})

        assert not (tmp_path / analysis_metrics.METRICS_NAME).exists()
        assert trace.timings["检测"] >= 0.0

    def test_没有workspace也不炸(self):
        trace = AnalysisTrace(SimpleNamespace(), "prj_test")

        record = trace.finish({"segments": []})

        assert record["project_id"] == "prj_test"
        assert record["timings"] == {}


class TestTiming:
    def test_同名阶段累加(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        with trace.stage("配镜"):
            time.sleep(0.004)
        with trace.stage("配镜"):
            time.sleep(0.004)

        assert trace.timings["配镜"] >= 0.007

    def test_timed_包装保留返回值(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")

        result = trace.timed("文案理解", lambda value: value * 2)(21)

        assert result == 42
        assert trace.timings["文案理解"] >= 0.0

    def test_lap_按起点记耗时(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        mark = trace.mark()
        time.sleep(0.004)

        trace.lap("切段", mark)

        assert trace.timings["切段"] >= 0.003

    def test_counted_统计调用次数(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")
        classify = trace.counted("classify_calls", lambda shot: shot + 1)

        assert [classify(index) for index in range(3)] == [1, 2, 3]
        assert trace.counts["classify_calls"] == 3

    def test_并发打点不丢数(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")

        def work() -> None:
            for _ in range(20):
                trace.count("ocr_calls")
                with trace.stage("OCR"):
                    pass

        threads = [threading.Thread(target=work) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert trace.counts["ocr_calls"] == 80
        assert trace.timings["OCR"] >= 0.0

    def test_异常也记这段耗时(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path), "prj_test")

        try:
            with trace.stage("配镜"):
                raise RuntimeError("模型挂了")
        except RuntimeError:
            pass

        assert "配镜" in trace.timings


class TestQueueWait:
    def test_从任务创建时间算排队等待(self, tmp_path):
        trace = AnalysisTrace(_state(tmp_path, queue_sec=12.0), "prj_test")

        assert trace.queue_wait_sec is not None
        assert 10.0 <= trace.queue_wait_sec <= 14.0

    def test_没有任务管理就留空(self, tmp_path):
        trace = AnalysisTrace(SimpleNamespace(config=SimpleNamespace(
            library_dir=tmp_path / "library")), "prj_test")

        assert trace.queue_wait_sec is None
