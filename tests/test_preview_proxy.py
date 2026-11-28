"""预览代理判定：Chromium 解不了的编码/像素格式要转 H.264，能播的别白转。

黑屏的常见根因不是文件坏了，而是浏览器解不了：HEVC、H.264 10bit/4:2:2、ProRes。
这里守住判定表，别为了省事把所有素材都转一遍（大文件转一次很慢）。
"""

import pytest

from server.infra.media import preview_proxy
from server.infra.media.preview_proxy import needs_proxy, proxy_of


@pytest.mark.parametrize("codec,pixels,expected", [
    ("hevc", "yuv420p", True),
    ("h265", "", True),
    ("prores", "yuv422p10le", True),
    ("h264", "yuv420p", False),
    ("h264", "yuvj420p", False),
    ("h264", "yuv420p10le", True),
    ("h264", "yuv422p", True),
    ("vp9", "yuv420p", False),
    ("av1", "yuv420p", False),
    ("", "", True),
])
def test_预览代理判定(codec, pixels, expected):
    assert needs_proxy(codec, pixels) is expected


def test_540p代理短GOP且分档缓存(tmp_path, monkeypatch):
    calls = []

    def fake_run(command, check, capture_output):
        calls.append(command)
        from pathlib import Path
        Path(command[-1]).write_bytes(b"fake mp4")

    monkeypatch.setattr(preview_proxy.subprocess, "run", fake_run)
    monkeypatch.setattr(preview_proxy, "find_ffmpeg", lambda: "ffmpeg")
    source = tmp_path / "a.mp4"
    source.write_bytes(b"source")

    path = proxy_of(tmp_path, source, "h264", profile=preview_proxy.PROFILE_540P)

    command = calls[0]
    assert "-vf" in command
    assert command[command.index("-vf") + 1] == "scale=-2:540"
    assert command[command.index("-g") + 1] == "12"
    assert path.is_file()

    # 命中缓存不再转
    again = proxy_of(tmp_path, source, "h264", profile=preview_proxy.PROFILE_540P)
    assert again == path
    assert len(calls) == 1

    # 档位进缓存键：compat 是另一份文件
    compat = proxy_of(tmp_path, source, "h264", profile=preview_proxy.PROFILE_COMPAT)
    assert compat != path


def test_540p命令列表逐字节不变(monkeypatch):
    """540p 是兼容性基线：命令顺序/参数一字不差，防止顺手改坏旧档。"""
    monkeypatch.setattr(preview_proxy, "find_ffmpeg", lambda: "ffmpeg")
    from pathlib import Path

    command = preview_proxy._command_of(Path("a.mp4"), "540p", 540,
                                        Path("out.mp4"))

    assert command == [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", "a.mp4", "-map", "0:v:0", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-vf", "scale=-2:540", "-g", "12",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "out.mp4",
    ]


def test_720p与不放大规则(monkeypatch):
    monkeypatch.setattr(preview_proxy, "find_ffmpeg", lambda: "ffmpeg")
    from pathlib import Path

    assert preview_proxy._scale_height("720p", 1280) == 720
    assert preview_proxy._scale_height("720p", 480) == 480
    command = preview_proxy._command_of(Path("a.mp4"), "720p", 480,
                                        Path("out.mp4"))
    assert command[command.index("-vf") + 1] == "scale=-2:480"
    assert command[command.index("-g") + 1] == "12"


def test_1080p兼容代理保持源分辨率(monkeypatch):
    monkeypatch.setattr(preview_proxy, "find_ffmpeg", lambda: "ffmpeg")
    from pathlib import Path

    # 720×1280 的 HEVC：不缩，保持 1280 高（原画质）
    assert preview_proxy._scale_height("1080p", 1280) is None
    command = preview_proxy._command_of(Path("a.mp4"), "1080p", None,
                                        Path("out.mp4"))
    assert "-vf" not in command
    # 只有源高 >1920 才降到 1920
    assert preview_proxy._scale_height("1080p", 2160) == 1920
    scaled = preview_proxy._command_of(Path("a.mp4"), "1080p", 1920,
                                       Path("out.mp4"))
    assert scaled[scaled.index("-vf") + 1] == "scale=-2:1920"
