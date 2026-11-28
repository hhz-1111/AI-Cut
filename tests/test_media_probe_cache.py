"""探测结果缓存：同一个素材反复写回不该反复 ffprobe。"""

from types import SimpleNamespace

from server.infra.media import details as details_module
from server.infra.media.details import FFprobeMediaProbe


def _fake_info(frame_count: int = 42) -> SimpleNamespace:
    return SimpleNamespace(
        video=None, frame_count=frame_count, has_audio=False, has_video=True, fps=30,
    )


def test_details_reuse_cached_probe(tmp_path, monkeypatch):
    media = tmp_path / "a.mp4"
    media.write_bytes(b"fake")
    calls: list[str] = []

    def fake_probe(path, options=None):
        calls.append(str(path))
        return _fake_info()

    monkeypatch.setattr(details_module, "probe", fake_probe)
    probe = FFprobeMediaProbe()

    first = probe.details_of(media)
    second = probe.details_of(media)
    assert calls == [str(media)]
    assert first is second and second.frame_count == 42


def test_details_reprobe_after_file_changed(tmp_path, monkeypatch):
    media = tmp_path / "b.mp4"
    media.write_bytes(b"fake")
    calls: list[str] = []

    def fake_probe(path, options=None):
        calls.append(str(path))
        return _fake_info(len(calls))

    monkeypatch.setattr(details_module, "probe", fake_probe)
    probe = FFprobeMediaProbe()
    probe.details_of(media)
    media.write_bytes(b"fake changed")  # mtime/size 变了，旧缓存必须失效
    again = probe.details_of(media)
    assert len(calls) == 2
    assert again.frame_count == 2
