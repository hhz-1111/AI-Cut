"""OCR 密集补扫：采样步长、同文合并、只补缺口、范围裁剪、请求上限。

不依赖网络：Fake BatchReader + 假 probe/extract_frames；d42 基线只读真实缓存文件。
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.domain.video.script import Caption
from server.infra.video import dense_script

FPS = 25.0
ROOT = Path(__file__).resolve().parents[1]
D42_VIDEO = ROOT / "workspace/library/上传/d42b7b3b5e82afb55dfeac855ea80cfe.mp4"


class FakeReader:
    """按"帧号 → 文字"的表回答；没配的帧当空字幕。"""

    def __init__(self, texts: dict[int, str], fps: float = FPS, default: str = ""):
        self.texts = texts
        self.fps = fps
        self.default = default
        self.calls: list[list[int]] = []

    def __call__(self, frames, times):
        group = [round(time * self.fps) for time in times]
        self.calls.append(group)
        return [{"n": index + 1, "text": self.texts.get(frame, self.default)}
                for index, frame in enumerate(group)]


@pytest.fixture()
def fake_video(monkeypatch):
    """不碰 ffmpeg：probe 给 fps，抽帧给假字节。"""
    monkeypatch.setattr(dense_script, "probe", lambda video: SimpleNamespace(fps=FPS))
    monkeypatch.setattr(
        dense_script, "extract_frames",
        lambda video, frames, width=0, fps=0: [b"frame"] * len(frames))


class TestSampling:
    def test_按固定步长采样并补尾帧(self):
        frames = dense_script.dense_sample_frames([(84, 180)], 12)

        assert frames[:2] == [84, 96]
        assert 168 in frames
        assert frames[-1] == 179, "尾帧要补，避免最后一段字落在两采样点之间"
        assert all(84 <= frame < 180 for frame in frames)

    def test_相邻范围先合并_不重复采样(self):
        frames = dense_script.dense_sample_frames([(0, 100), (90, 200)], 12)

        assert frames == sorted(set(frames))
        assert 0 in frames and 199 in frames

    def test_空范围返回空(self):
        assert dense_script.dense_sample_frames([], 12) == []

    def test_merge_ranges_合并重叠和相接(self):
        assert dense_script.merge_ranges([(10, 20), (20, 30), (50, 60)]) == [
            (10, 30), (50, 60)]


class TestDenseReading:
    def test_同文合并成一条_起止按实际采样帧号(self, fake_video):
        texts = {84: "年纪大", 96: "年纪大", 108: "年纪大",
                 120: "没有基础啊", 132: "没有基础啊"}
        reading = dense_script.read_captions_dense(
            "v.mp4", [(84, 144)], step_frames=12, reader=FakeReader(texts))

        assert [(c.start_frame, c.end_frame, c.text) for c in reading.captions] == [
            (84, 120, "年纪大"), (120, 143, "没有基础啊")]

    def test_一次请求3帧(self, fake_video):
        reader = FakeReader({}, default="字幕")
        dense_script.read_captions_dense(
            "v.mp4", [(0, 60)], step_frames=12, max_requests=10, reader=reader)

        assert all(len(group) <= 3 for group in reader.calls)
        assert [len(group) for group in reader.calls] == [3, 3]

    def test_请求上限生效(self, fake_video):
        reader = FakeReader({}, default="字幕")
        reading = dense_script.read_captions_dense(
            "v.mp4", [(0, 1200)], step_frames=12, max_requests=2, reader=reader)

        assert reading.requests == 2
        assert len(reader.calls) == 2
        assert len(reading.frames) == 6, "2 个请求 × 3 帧"
        assert reading.truncated is True

    def test_只采样指定范围(self, fake_video):
        reader = FakeReader({}, default="字幕")
        reading = dense_script.read_captions_dense(
            "v.mp4", [(0, 24), (1000, 1024)], step_frames=12,
            max_requests=10, reader=reader)

        assert all(frame < 24 or frame >= 1000 for frame in reading.frames)

    def test_空字幕不产生caption(self, fake_video):
        reading = dense_script.read_captions_dense(
            "v.mp4", [(0, 36)], step_frames=12, reader=FakeReader({}))

        assert reading.captions == []


class TestMerge:
    def test_同文不动(self):
        existing = [Caption(84, 120, "年纪大")]
        merged = dense_script.merge_dense_captions(
            existing, [Caption(84, 120, "年纪大")])

        assert merged.repaired == [] and merged.added == []
        assert merged.captions == existing

    def test_错字原位修复_时间沿用旧条(self):
        existing = [Caption(245, 297, "没有基础啊")]
        merged = dense_script.merge_dense_captions(
            existing, [Caption(252, 264, "年纪大")])

        assert merged.added == []
        assert [(c.start_frame, c.end_frame, c.text) for c in merged.captions] == [
            (245, 297, "年纪大")]
        assert merged.repaired[0].text == "年纪大"

    def test_旧文案没有的才新增(self):
        existing = [Caption(0, 24, "前面")]
        merged = dense_script.merge_dense_captions(
            existing, [Caption(478, 502, "现在只需要一张垫子")])

        assert len(merged.added) == 1
        assert merged.captions[-1].text == "现在只需要一张垫子"
        assert len(merged.captions) == 2

    def test_旧文案跨两句真字幕_按密集边界拆开(self):
        """d42：245-297 实际是「年纪大」+「没有基础啊」两句，只改字会丢一句。"""
        existing = [Caption(245, 297, "没有基础啊")]
        dense = [Caption(252, 276, "年纪大"), Caption(276, 300, "没有基础啊")]
        merged = dense_script.merge_dense_captions(existing, dense)

        assert [(c.start_frame, c.end_frame, c.text) for c in merged.captions] == [
            (245, 276, "年纪大"), (276, 297, "没有基础啊")]

    def test_旧文案跨两句_长句在后也拆(self):
        """d42：478-543 实际是「现在只需要一张垫子」+「每天20分钟」。"""
        existing = [Caption(478, 543, "每天20分钟")]
        dense = [Caption(480, 516, "现在只需要一张垫子"),
                 Caption(516, 552, "每天20分钟")]
        merged = dense_script.merge_dense_captions(existing, dense)

        assert [(c.start_frame, c.end_frame, c.text) for c in merged.captions] == [
            (478, 516, "现在只需要一张垫子"), (516, 543, "每天20分钟")]

    def test_相邻同文补条会并成一条(self):
        existing = []
        dense = [Caption(478, 492, "现在只需要一张垫子"),
                 Caption(492, 502, "现在只需要一张垫子")]
        merged = dense_script.merge_dense_captions(existing, dense)

        assert [(c.start_frame, c.end_frame) for c in merged.captions] == [(478, 502)]


class TestSuspectRanges:
    def test_没有旧文案盖住的缺口(self):
        existing = [Caption(0, 50, "有字"), Caption(100, 150, "有字")]

        assert dense_script.suspect_ranges(existing, [(0, 200)], min_gap=12) == [
            (50, 100), (150, 200)]

    def test_空文案不算覆盖(self):
        existing = [Caption(0, 50, "")]

        assert dense_script.suspect_ranges(existing, [(0, 50)], min_gap=1) == [(0, 50)]


@pytest.mark.skipif(not D42_VIDEO.is_file(), reason="本地没有 d42 片源")
def test_d42_真实缓存两句出现在正确时间附近():
    """d42 基线：真实补扫结果已写回缓存时，这两句要在 ±0.5s（12 帧）内。"""
    cache = ROOT / "workspace/video_scripts.json"
    if not cache.is_file():
        pytest.skip("本地没有 video_scripts.json")
    items = json.loads(cache.read_text(encoding="utf-8")).get("items") or {}
    keys = [key for key in items if "d42b7b3b" in key]
    if not keys:
        pytest.skip("缓存里还没有 d42 这条（先跑 scripts/rescan_ocr.py）")
    captions = [Caption(item["start_frame"], item["end_frame"], item.get("text", ""))
                for item in items[keys[0]].get("captions") or []]

    def near(text: str, frame: int, tolerance: int = 12) -> bool:
        return any(cap.text == text
                   and cap.start_frame - tolerance <= frame <= cap.end_frame + tolerance
                   for cap in captions)

    assert near("年纪大", 255), f"10.2s（255 帧）附近没读到「年纪大」：{captions}"
    assert near("现在只需要一张垫子", 478), \
        f"19.1s（478 帧）附近没读到「现在只需要一张垫子」：{captions}"
