"""抽帧：给了 fps 走快速 seek，失败退回老办法；批量并发但顺序不变。"""

import threading
import time
from fractions import Fraction

import pytest

from server.infra.video import vision

FPS = Fraction(30, 1)


def test_给了fps先走快速seek(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(vision, "_extract_seek",
                        lambda video, frame, width, fps: calls.append("seek") or b"fast")
    monkeypatch.setattr(vision, "_extract_scan",
                        lambda video, frame, width: pytest.fail("不该退回老办法"))

    assert vision.extract_frame("v.mp4", 620, width=480, fps=FPS) == b"fast"
    assert calls == ["seek"]


def test_快速seek失败就退回按帧号过滤(monkeypatch):
    """老办法慢但一定出图 —— 快速 seek 抽不出来时不能直接报错。"""
    monkeypatch.setattr(vision, "_extract_seek", lambda *args: None)
    monkeypatch.setattr(vision, "_extract_scan", lambda *args: b"slow")

    assert vision.extract_frame("v.mp4", 620, width=480, fps=FPS) == b"slow"


def test_没给fps保持老行为(monkeypatch):
    monkeypatch.setattr(vision, "_extract_seek",
                        lambda *args: pytest.fail("没给 fps 不该走快速 seek"))
    monkeypatch.setattr(vision, "_extract_scan", lambda *args: b"slow")

    assert vision.extract_frame("v.mp4", 620) == b"slow"


def test_批量抽帧保持顺序(monkeypatch):
    def fake(video, frame, width=480, fps=None):
        return f"frame-{frame}".encode()

    monkeypatch.setattr(vision, "extract_frame", fake)

    assert vision.extract_frames("v.mp4", [5, 1, 9], fps=FPS) == [
        b"frame-5", b"frame-1", b"frame-9"]


def test_批量抽帧确实并发(monkeypatch):
    tracker = {"active": 0, "peak": 0}
    guard = threading.Lock()

    def fake(video, frame, width=480, fps=None):
        with guard:
            tracker["active"] += 1
            tracker["peak"] = max(tracker["peak"], tracker["active"])
        time.sleep(0.03)
        with guard:
            tracker["active"] -= 1
        return b"frame"

    monkeypatch.setattr(vision, "extract_frame", fake)
    vision.extract_frames("v.mp4", list(range(6)), fps=FPS)

    assert tracker["peak"] >= 2, "应该真的开了多个线程去解码"


def test_单帧抽不出来抛同一类错误(monkeypatch):
    """批量里只要有一帧出不来就抛 VisionUnavailable，让调用方决定怎么兜。"""
    monkeypatch.setattr(vision, "_extract_seek", lambda *args: None)

    def fake_scan(video, frame, width):
        if frame == 1:
            return b"ok"
        raise vision.VisionUnavailable("第 0 帧抽不出来")

    monkeypatch.setattr(vision, "_extract_scan", fake_scan)

    with pytest.raises(vision.VisionUnavailable):
        vision.extract_frames("v.mp4", [1, 0], fps=FPS)


def test_空帧表直接返回空(monkeypatch):
    monkeypatch.setattr(vision, "extract_frame",
                        lambda *args, **kwargs: pytest.fail("没帧可抽不该开线程池"))

    assert vision.extract_frames("v.mp4", [], fps=FPS) == []


@pytest.mark.render
def test_快速seek和老办法抽到的是同一帧(tmp_path):
    """-ss 故意偏半帧，是为了别把目标帧自己丢掉 —— 拿会动的测试图验一遍。"""
    import subprocess

    from server.infra.media import find_ffmpeg, probe

    source = tmp_path / "src.mp4"
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc=size=240x180:rate=30",
               "-frames:v", "60", "-pix_fmt", "yuv420p", "-c:v", "libx264",
               str(source)]
    subprocess.run(command, check=True)
    fps = probe(source).fps

    for frame in (0, 5, 29, 59):
        assert vision._extract_seek(str(source), frame, 240, fps) == \
            vision._extract_scan(str(source), frame, 240), f"第 {frame} 帧抽错位了"


def test_快速seek只偏0_1帧_不再偏半帧(monkeypatch):
    """2026-11-14 修的帧号 bug：-ss 偏半帧时 ffmpeg 会从前一帧开始输出。

    所以这里钉死 -ss 的位置：必须只比目标帧早 0.1 帧，不能早半帧。
    """
    seen: dict = {}

    class Result:
        returncode = 0
        stdout = b"jpeg"

    def fake_run(command, capture_output):
        seen["command"] = command
        return Result()

    monkeypatch.setattr(vision.subprocess, "run", fake_run)
    monkeypatch.setattr(vision, "find_ffmpeg", lambda: "ffmpeg")

    vision._extract_seek("v.mp4", 186, 0, Fraction(30, 1))

    command = seen["command"]
    seconds = float(command[command.index("-ss") + 1])
    expected = (186 - Fraction(1, 10)) / 30
    assert abs(seconds - float(expected)) < 1e-6
    assert abs(seconds - 185.5 / 30) > 0.01, "不能又退回偏半帧"
