from fractions import Fraction

import pytest

from server.domain.timeline.timecode import (
    DEFAULT_FPS,
    format_timecode,
    frame_to_ms,
    frame_to_sec,
    ms_to_frame,
    parse_fps,
    parse_timecode,
    sec_to_frame,
)

FPS_2997 = Fraction(30000, 1001)


class TestParseFps:
    @pytest.mark.parametrize("text,expected", [
        ("29.97", Fraction(30000, 1001)),
        ("30", Fraction(30, 1)),
        ("25", Fraction(25, 1)),
        ("23.976", Fraction(24000, 1001)),
        ("30000/1001", Fraction(30000, 1001)),
        ("60", Fraction(60, 1)),
    ])
    def test_常见帧率写法(self, text, expected):
        assert parse_fps(text) == expected

    def test_数字和字符串走同一条路(self):
        # 29.97 指的是 NTSC 标准，不是精确的 2997/100
        assert parse_fps(29.97) == Fraction(30000, 1001)
        assert parse_fps(29.97) == parse_fps("29.97")
        assert parse_fps(23.976) == parse_fps("23.976")

    def test_要精确分数就直接写分数(self):
        assert parse_fps("2997/100") == Fraction(2997, 100)


class TestFrameSecRoundTrip:
    @pytest.mark.parametrize("fps", [Fraction(30, 1), Fraction(25, 1), FPS_2997,
                                     Fraction(24000, 1001), Fraction(60, 1)])
    def test_一万帧来回换算不漂(self, fps):
        for frame in range(0, 10000, 7):
            assert sec_to_frame(frame_to_sec(frame, fps), fps) == frame

    def test_基准值(self):
        assert sec_to_frame(12.5, DEFAULT_FPS) == 375
        assert sec_to_frame(18.0, DEFAULT_FPS) == 540
        assert sec_to_frame(180.0, DEFAULT_FPS) == 5400

    def test_四舍五入不截断(self):
        # 0.99 帧应该进位成第 1 帧，截断的话会算成第 0 帧
        assert sec_to_frame(Fraction(99, 100) / 30, DEFAULT_FPS) == 1

    def test_毫秒换算往返(self):
        for frame in (0, 1, 375, 540, 5399):
            assert ms_to_frame(frame_to_ms(frame, DEFAULT_FPS), DEFAULT_FPS) == frame

    def test_29_97_的漂移不会累积(self):
        # 用 float 算 29.97 的时候这里会错，这是选 Fraction 的原因
        one_hour = 3600
        frame = sec_to_frame(one_hour, FPS_2997)
        assert frame == 107892
        assert frame_to_sec(frame, FPS_2997) == Fraction(107892 * 1001, 30000)


class TestFormatTimecode:
    @pytest.mark.parametrize("frame,expected", [
        (0, "00:00:00:00"),
        (15, "00:00:00:15"),
        (30, "00:00:01:00"),
        (375, "00:00:12:15"),
        (540, "00:00:18:00"),
        (5400, "00:03:00:00"),
        (108000, "01:00:00:00"),
    ])
    def test_时间码格式(self, frame, expected):
        assert format_timecode(frame, DEFAULT_FPS) == expected


class TestParseTimecode:
    @pytest.mark.parametrize("text,expected", [
        ("12.5", 375),
        ("18", 540),
        ("00:12", 360),
        ("00:00:12:15", 375),
        ("00:03:00:00", 5400),
        ("01:00:00", 108000),
    ])
    def test_四种写法都认(self, text, expected):
        assert parse_timecode(text, DEFAULT_FPS) == expected

    @pytest.mark.parametrize("bad", ["", "  ", "abc", "12:ab", "1:2:3:4:5"])
    def test_乱输入报错而不是静默出错(self, bad):
        with pytest.raises(ValueError):
            parse_timecode(bad, DEFAULT_FPS)

    def test_和格式化是对称的(self):
        for frame in (0, 375, 540, 5400, 108000):
            assert parse_timecode(format_timecode(frame, DEFAULT_FPS), DEFAULT_FPS) == frame
