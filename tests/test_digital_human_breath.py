"""气口：切点纯逻辑 + 服务层并发/异常硬化（不真跑 ffmpeg/模型）。"""

import logging
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from server.api import digital_human_breath_service as breath_service
from server.api import routes_digital_human_breath as breath_routes
from server.api.digital_human_breath_service import BreathError, DigitalHumanBreathService
from server.domain.digital_human.breath import (
    BreathCut,
    SpeechSpan,
    mode_config,
    plan_breath,
)
from server.infra.digital_human import audio_edit
from server.infra.digital_human.store import DigitalHumanTaskStore, TaskNotFoundError
from server.infra.digital_human.vad import VadError


def test_short_gap_is_kept_and_long_gap_is_shortened():
    spans = [SpeechSpan(0, 1000), SpeechSpan(1500, 2500)]
    plan = plan_breath(spans, 2500, "normal")
    cuts = [cut for cut in plan.cuts if cut.original_gap_ms > 200]
    assert len(cuts) == 1
    assert cuts[0].start_ms == 1100
    assert cuts[0].end_ms == 1460
    assert plan.saved_ms == 360


def test_no_speech_keeps_audio_untouched():
    plan = plan_breath([], 3000, "normal")
    assert plan.cuts == ()
    assert plan.processed_ms == 3000


def test_light_mode_cuts_less_than_strong():
    spans = [SpeechSpan(0, 1000), SpeechSpan(1400, 3000)]
    light = plan_breath(spans, 3000, "light")
    strong = plan_breath(spans, 3000, "strong")
    assert strong.saved_ms > light.saved_ms
    assert mode_config("strong")["long_gap_ms"] < mode_config("light")["long_gap_ms"]


def test_cut_has_keep_gap():
    spans = [SpeechSpan(0, 1000), SpeechSpan(1800, 2800)]
    plan = plan_breath(spans, 2800, "normal")
    gap_cut = next(cut for cut in plan.cuts if cut.original_gap_ms > 200)
    assert isinstance(gap_cut, BreathCut)
    assert gap_cut.keep_gap_ms == 100


# ---------- 服务层：单飞、限流、异常 ----------


class FakeVad:
    """可控 VAD：可阻塞、可报错、可数调用次数，避免跑 onnxruntime。"""

    def __init__(self, spans=None, total_ms=60000, error=None,
                 gate=None, entered=None):
        self.spans = list(spans or [])
        self.total_ms = total_ms
        self.error = error
        self.gate = gate
        self.entered = entered
        self.calls = 0

    def detect(self, audio_path):
        self.calls += 1
        if self.entered is not None:
            self.entered.set()
        if self.gate is not None:
            self.gate.wait(5)
        if self.error is not None:
            raise self.error
        return list(self.spans), self.total_ms


def _patch_media(monkeypatch):
    """把 ffmpeg/波形换成假的：服务层测试只关心并发和异常路径。"""
    monkeypatch.setattr(breath_service, "render_cuts",
                        lambda source, cuts, target: target.write_bytes(b"out") or target)
    monkeypatch.setattr(breath_service, "waveform", lambda path, bins=600: [0.1, 0.2])


def _service(tmp_path, vad):
    root = tmp_path / "digital_human"
    store = DigitalHumanTaskStore(root)
    task = store.create("测试", "text", text="你好")
    audio = root / task["id"] / "audio.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake-mp3")
    store.update(task["id"], audio_path=str(audio), status="draft")
    service = DigitalHumanBreathService(root, store, vad, heavy_wait_sec=0.05)
    return service, store, task["id"]


def _run_in_thread(service, task_id, results):
    def run():
        try:
            results["ok"] = service.analyze(task_id)
        except Exception as exc:  # noqa: BLE001 —— 测试要收下异常看它是什么
            results["err"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_同一任务并发检查_只跑一次_VAD(tmp_path, monkeypatch):
    _patch_media(monkeypatch)
    gate, entered = threading.Event(), threading.Event()
    vad = FakeVad(spans=[SpeechSpan(0, 1000)], total_ms=60000,
                  gate=gate, entered=entered)
    service, _store, task_id = _service(tmp_path, vad)
    results: dict = {}

    thread = _run_in_thread(service, task_id, results)
    assert entered.wait(2), "第一路分析没进 VAD"
    with pytest.raises(BreathError) as err:
        service.analyze(task_id)
    assert "正在处理气口" in str(err.value)
    gate.set()
    thread.join(5)

    assert "ok" in results, results.get("err")
    assert vad.calls == 1, "并发第二路不该再跑 VAD"


def test_检查中应用气口_也被单飞挡住(tmp_path, monkeypatch):
    _patch_media(monkeypatch)
    gate, entered = threading.Event(), threading.Event()
    vad = FakeVad(spans=[SpeechSpan(0, 1000)], total_ms=60000,
                  gate=gate, entered=entered)
    service, _store, task_id = _service(tmp_path, vad)
    results: dict = {}

    thread = _run_in_thread(service, task_id, results)
    assert entered.wait(2)
    with pytest.raises(BreathError) as err:
        service.apply(task_id)
    assert "正在处理气口" in str(err.value)
    gate.set()
    thread.join(5)
    assert vad.calls == 1


def test_两个任务并发_全局只允许一条重活(tmp_path, monkeypatch):
    _patch_media(monkeypatch)
    gate, entered = threading.Event(), threading.Event()
    vad = FakeVad(spans=[SpeechSpan(0, 1000)], total_ms=60000,
                  gate=gate, entered=entered)
    service, _store, task_id = _service(tmp_path, vad)
    root = tmp_path / "digital_human"
    other = service.store.create("另一条", "text", text="另一条")
    other_audio = root / other["id"] / "audio.mp3"
    other_audio.parent.mkdir(parents=True, exist_ok=True)
    other_audio.write_bytes(b"other")
    service.store.update(other["id"], audio_path=str(other_audio), status="draft")
    results: dict = {}

    thread = _run_in_thread(service, task_id, results)
    assert entered.wait(2)
    with pytest.raises(BreathError) as err:
        service.analyze(other["id"])
    assert "已有气口检查在跑" in str(err.value)
    gate.set()
    thread.join(5)
    assert vad.calls == 1


def test_VAD报错_转中文并标记失败(tmp_path, monkeypatch):
    _patch_media(monkeypatch)
    service, store, task_id = _service(tmp_path, FakeVad(error=VadError("模型文件坏了")))

    with pytest.raises(BreathError) as err:
        service.analyze(task_id)

    assert "模型文件坏了" in str(err.value)
    assert store.get(task_id)["breath_status"] == "failed"


def test_意外异常_也转中文并记日志_进程继续(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(breath_service, "render_cuts",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("渲染炸了")))
    monkeypatch.setattr(breath_service, "waveform", lambda path, bins=600: [0.1])
    service, store, task_id = _service(tmp_path, FakeVad(spans=[SpeechSpan(0, 900)]))
    caplog.set_level(logging.WARNING)

    with pytest.raises(BreathError) as err:
        service.analyze(task_id)

    assert "气口检查出错（RuntimeError）" in str(err.value)
    assert store.get(task_id)["breath_status"] == "failed"
    assert task_id in caplog.text and "RuntimeError" in caplog.text
    # 失败不卡死：换成正常渲染后同一个服务还能继续分析
    monkeypatch.setattr(breath_service, "render_cuts",
                        lambda source, cuts, target: target.write_bytes(b"out") or target)
    assert service.analyze(task_id)["status"] == "ready"


def test_两分钟音频_正常分析(tmp_path, monkeypatch):
    _patch_media(monkeypatch)
    vad = FakeVad(spans=[SpeechSpan(0, 5000), SpeechSpan(10000, 115000)],
                  total_ms=120000)
    service, _store, task_id = _service(tmp_path, vad)

    view = service.analyze(task_id)

    assert view["status"] == "ready"
    assert view["original_sec"] == pytest.approx(120.0, abs=0.01)
    assert view["cut_count"] > 0
    assert view["processed_sec"] < view["original_sec"]


def test_ffmpeg超时_与编码异常都变中文错误(monkeypatch):
    monkeypatch.setattr(audio_edit, "find_ffmpeg", lambda: "ffmpeg")

    def timeout_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=120)

    monkeypatch.setattr(audio_edit.subprocess, "run", timeout_run)
    with pytest.raises(audio_edit.AudioEditError) as err:
        audio_edit._run_ffmpeg(["-i", "a.mp3", "b.wav"])
    assert "音频处理失败" in str(err.value)

    def broken_decode(*args, **kwargs):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad stderr")

    monkeypatch.setattr(audio_edit.subprocess, "run", broken_decode)
    with pytest.raises(audio_edit.AudioEditError):
        audio_edit._run_ffmpeg(["-i", "a.mp3", "b.wav"])


def test_接口兜底_404_400_500都有人话():
    assert breath_routes._http(TaskNotFoundError("没有这条任务")).status_code == 404
    assert breath_routes._http(BreathError("这条任务正在检查气口")).status_code == 400
    unknown = breath_routes._http(RuntimeError("内置细节不要直接暴露"))
    assert unknown.status_code == 500
    assert "气口处理失败" in str(unknown.detail)


def test_路由层兜底_未捕获异常也不会让进程退出():
    class Boom:
        def analyze(self, *args):
            raise RuntimeError("boom")

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(digital_human_breath=Boom())))

    with pytest.raises(HTTPException) as err:
        breath_routes.analyze_breath(request, "task1",
                                     breath_routes.AnalyzeBody(mode="normal"))

    assert err.value.status_code == 500
    assert "气口处理失败" in str(err.value.detail)
