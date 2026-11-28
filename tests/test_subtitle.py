"""字幕引擎测试。

重点盯颜色转换：写错了不会报错，只会显示成另一种颜色。
"""

from fractions import Fraction

import pytest

from server.domain.subtitle import (
    ALIGN_BOTTOM,
    AssError,
    SubtitleLine,
    SubtitleStyle,
    ass_font_size,
    build,
    escape_text,
    frame_to_ass_time,
    rgb_to_ass,
)

FPS = Fraction(30, 1)


class TestRgbToAss:
    """ASS 是 &HAABBGGRR，字节是反的。这是最容易错的地方。"""

    def test_三原色的字节顺序(self):
        # 注意 R 在最右边：蓝 #0000FF → &H00FF0000
        assert rgb_to_ass("#FF0000") == "&H000000FF"
        assert rgb_to_ass("#00FF00") == "&H0000FF00"
        assert rgb_to_ass("#0000FF") == "&H00FF0000"
        assert rgb_to_ass("#FFFFFF") == "&H00FFFFFF"
        assert rgb_to_ass("#000000") == "&H00000000"
        assert rgb_to_ass("#FFD400") == "&H0000D4FF"

    def test_可以不带井号_小写也认(self):
        assert rgb_to_ass("FF0000") == rgb_to_ass("#FF0000")
        assert rgb_to_ass("#ff0000") == rgb_to_ass("#FF0000")

    def test_透明度_0是不透明_255是全透明(self):
        assert rgb_to_ass("#FFFFFF", alpha=0) == "&H00FFFFFF"
        assert rgb_to_ass("#FFFFFF", alpha=255) == "&HFFFFFFFF"
        assert rgb_to_ass("#FFFFFF", alpha=128) == "&H80FFFFFF"

    @pytest.mark.parametrize("bad", ["", "#FFF", "红色", "#GGGGGG", "#12345", "#1234567"])
    def test_乱颜色要报错(self, bad):
        with pytest.raises(ValueError):
            rgb_to_ass(bad)

    def test_透明度超范围要报错(self):
        with pytest.raises(ValueError):
            rgb_to_ass("#FFFFFF", alpha=256)


class TestFrameToAssTime:
    """ASS 时间是 H:MM:SS.cc，cc 是百分秒不是帧。"""

    @pytest.mark.parametrize("frame,expected", [
        (0, "0:00:00.00"),
        (15, "0:00:00.50"),
        (30, "0:00:01.00"),
        (375, "0:00:12.50"),
        (540, "0:00:18.00"),
        (5400, "0:03:00.00"),
        (108000, "1:00:00.00"),
    ])
    def test_换算(self, frame, expected):
        assert frame_to_ass_time(frame, FPS) == expected

    def test_小时位不补零但其余补零(self):
        # ASS 规范：小时不补零，分秒补零
        assert frame_to_ass_time(108000, FPS).startswith("1:")
        assert frame_to_ass_time(30, FPS) == "0:00:01.00"

    def test_帧率是0要报错(self):
        with pytest.raises(AssError):
            frame_to_ass_time(10, Fraction(0, 1))


class TestEscapeText:
    def test_大括号要转义(self):
        # 不转义的话，用户打 "{\\an7}" 会真的去改排版
        assert escape_text("{hello}") == r"\{hello\}"

    def test_反斜杠要转义(self):
        assert escape_text(r"a\b") == r"a\\b"

    def test_换行变_N(self):
        assert escape_text("第一行\n第二行") == r"第一行\N第二行"

    def test_普通中文不动(self):
        assert escape_text("今天价格很划算") == "今天价格很划算"


class TestSubtitleStyle:
    """定位与字高都以 1080×1920 为基准，换画布等比缩放。"""

    def test_默认水平居中(self):
        # x 不填就是水平居中；y 用实测的默认中心
        tag = SubtitleStyle().position_tag((1080, 1920))
        assert tag == r"\pos(540,1347)\an5"

    def test_填了x就不居中(self):
        tag = SubtitleStyle(x=540).position_tag((1080, 1920))
        assert tag == r"\pos(540,1347)\an5"

    def test_改y纵向跟着动(self):
        low = SubtitleStyle(y=1347).position_tag((1080, 1920))
        high = SubtitleStyle(y=600).position_tag((1080, 1920))
        assert low == r"\pos(540,1347)\an5"
        assert high == r"\pos(540,600)\an5"

    def test_换画布坐标等比缩放(self):
        # 基准 1080×1920 上中心 (540,1347) → 720×1280 上应是 1.5 分之一
        style = SubtitleStyle(x=540, y=1347)
        assert style.position_tag((1080, 1920)) == r"\pos(540,1347)\an5"
        assert style.position_tag((720, 1280)) == r"\pos(360,898)\an5"

    @pytest.mark.parametrize("bad", [0, -1, -0.5])
    def test_字高不合法要报错(self, bad):
        with pytest.raises(ValueError):
            SubtitleStyle(size=bad).scaled_values((1080, 1920))

    def test_左右留边(self):
        assert SubtitleStyle(margin_side_ratio=0.05).margin_side(1080) == 54

    def test_字高换算成ASS字号(self):
        """实测标定：720p 画布上 Fontsize 94 得到墨迹高 56px（和原片一致）。"""
        font_size, _, _, _, _, _ = SubtitleStyle().scaled_values((720, 1280))
        assert font_size == 94

    def test_标定锚点不能被悄悄改掉(self):
        """锚点是照着剪映原片标定的（720p / 字号 94 / 墨迹高 56）。

        改它等于改掉"和剪映一致"这个前提，所以单独守着。

        ⚠️ 56 是**严阈值**（只算纯色填充）量出来的，跟
        `scripts/measure_style.py` 的口径一致。含抗锯齿量是 59px ——
        两种量法不能混用，换口径必须同时改锚点和量测工具。
        """
        from server.domain.subtitle.metrics import _ANCHOR
        assert _ANCHOR.canvas_height == 720
        assert _ANCHOR.font_size == 94
        assert _ANCHOR.ink_height == 56
        assert ass_font_size(56) == pytest.approx(94.0)

    def test_换画布字号等比缩放(self):
        """720p 和 1080p 用同一套数值，效果必须一致。"""
        style = SubtitleStyle()
        small, _, _, _, _, _ = style.scaled_values((720, 1280))
        large, _, _, _, _, _ = style.scaled_values((1080, 1920))
        assert small == 94
        assert large == 141                          # 94 × 1.5

    def test_字幕不做横向拉伸(self):
        _, _, scale_x, _, _, _ = SubtitleStyle().scaled_values((1080, 1920))
        assert scale_x == 100

    def test_描边粗细跟着画布缩放(self):
        """原片实测 720p 下描边 5.5px。"""
        _, small, _, _, _, _ = SubtitleStyle().scaled_values((720, 1280))
        _, large, _, _, _, _ = SubtitleStyle().scaled_values((1080, 1920))
        assert small == pytest.approx(5.5)
        assert large == pytest.approx(8.25)

    def test_换画布时字高等比缩放(self):
        style = SubtitleStyle(size=84.0, outline_width=8.25)
        scaled = style.scale_for(from_height=1920, to_height=1280)
        assert scaled.size == pytest.approx(56.0)          # 84 × 1280/1920
        assert scaled.outline_width == pytest.approx(5.5)

    def test_缩放比例算错会报错(self):
        with pytest.raises(ValueError):
            SubtitleStyle().scale_for(from_height=0, to_height=100)


class TestBuildDocument:
    def _lines(self):
        return [
            SubtitleLine(start_frame=0, end_frame=60, text="今天这个价格"),
            SubtitleLine(start_frame=60, end_frame=120, text="真的很划算"),
        ]

    def test_生成的结构完整(self):
        doc = build(self._lines(), SubtitleStyle(), (1080, 1920), FPS)
        assert "[Script Info]" in doc.content
        assert "[V4+ Styles]" in doc.content
        assert "[Events]" in doc.content
        assert "PlayResX: 1080" in doc.content
        assert "PlayResY: 1920" in doc.content
        assert doc.content.count("Dialogue:") == 2      # 两条字幕两行

    def test_字幕按时间排序(self):
        unordered = [
            SubtitleLine(start_frame=60, end_frame=120, text="第二条"),
            SubtitleLine(start_frame=0, end_frame=60, text="第一条"),
        ]
        doc = build(unordered, SubtitleStyle(), (1080, 1920), FPS)
        assert doc.content.index("第一条") < doc.content.index("第二条")

    def test_起止时间反了要报错(self):
        bad = [SubtitleLine(start_frame=100, end_frame=50, text="错了")]
        with pytest.raises(AssError):
            build(bad, SubtitleStyle(), (1080, 1920), FPS)

    def test_画布尺寸不对要报错(self):
        with pytest.raises(AssError):
            build(self._lines(), SubtitleStyle(), (0, 1920), FPS)

    def test_没有字幕也能生成(self):
        doc = build([], SubtitleStyle(), (1080, 1920), FPS)
        assert "Dialogue:" not in doc.content
        assert "[Events]" in doc.content

    def test_写出来的文件没有BOM(self, tmp_path):
        doc = build(self._lines(), SubtitleStyle(), (1080, 1920), FPS)
        target = tmp_path / "sub.ass"
        doc.save(target)
        raw = target.read_bytes()
        # 带 BOM 的话 libass 认不出第一行
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert raw.decode("utf-8").startswith("[Script Info]")

    def test_样式行里的颜色是BGR(self):
        style = SubtitleStyle(primary_color="#0000FF")   # 蓝
        doc = build(self._lines(), style, (1080, 1920), FPS)
        assert "&H00FF0000" in doc.content               # BGR 写法

    def test_默认字体写成libass认的内部名(self):
        """用户填"特黑体"，但 libass 只认字体文件里的家族名。"""
        doc = build(self._lines(), SubtitleStyle(), (1080, 1920), FPS)
        style_line = [l for l in doc.content.splitlines() if l.startswith("Style:")][0]
        assert ",Source Han Sans CN Heavy," in style_line
        assert "特黑体" not in doc.content

    def test_换字体能落到ASS里(self):
        for label, internal in [("思源黑体 Bold", "Source Han Sans CN Bold"),
                               ("OPPO Sans H", "OPPOSans H"),
                               ("OPPO Sans L", "OPPOSans L")]:
            doc = build(self._lines(), SubtitleStyle(font=label), (1080, 1920), FPS)
            assert f",{internal}," in doc.content

    def test_描边颜色和粗细可以改(self):
        style = SubtitleStyle(outline_color="#FF0000", outline_width=15.0)
        doc = build(self._lines(), style, (1080, 1920), FPS)
        style_line = [l for l in doc.content.splitlines() if l.startswith("Style:")][0]
        fields = style_line.split(",")
        assert fields[5] == "&H000000FF"        # 红，BGR 写法
        assert float(fields[16]) == 15.0        # 描边粗细

    def test_字体颜色可以改(self):
        style = SubtitleStyle(primary_color="#FFFFFF")
        doc = build(self._lines(), style, (1080, 1920), FPS)
        style_line = [l for l in doc.content.splitlines() if l.startswith("Style:")][0]
        assert style_line.split(",")[3] == "&H00FFFFFF"

    def test_默认填充色是白色(self):
        """素材里多条字幕的众数色都是纯白，不是金色。"""
        assert SubtitleStyle().primary_color == "#FFFFFF"

    def test_逐行颜色覆盖(self):
        """剪映同一条片子里不同行颜色不同，所以要支持逐行指定。"""
        lines = [
            SubtitleLine(0, 30, "白的一行"),
            SubtitleLine(30, 60, "金的一行", color="#F8DF11"),
        ]
        doc = build(lines, SubtitleStyle(), (1080, 1920), FPS)
        dialogues = [l for l in doc.content.splitlines() if l.startswith("Dialogue:")]
        assert r"\c&H00FFFFFF" in dialogues[0]      # 白（BGR 写出来还是 FFFFFF）
        assert r"\c&H0011DFF8" in dialogues[1]      # 金 #F8DF11 → BGR 11DFF8

    def test_逐行描边色覆盖(self):
        lines = [SubtitleLine(0, 30, "红字蓝边", color="#FF0000",
                              outline_color="#0000FF")]
        doc = build(lines, SubtitleStyle(), (1080, 1920), FPS)
        line = [l for l in doc.content.splitlines() if l.startswith("Dialogue:")][0]
        assert r"\c&H000000FF" in line              # 红
        assert r"\3c&H00FF0000" in line             # 蓝

    def test_逐行颜色不影响别的行(self):
        lines = [
            SubtitleLine(0, 30, "第一行", color="#FF0000"),
            SubtitleLine(30, 60, "第二行"),
        ]
        doc = build(lines, SubtitleStyle(), (1080, 1920), FPS)
        dialogues = [l for l in doc.content.splitlines() if l.startswith("Dialogue:")]
        assert r"\c&H000000FF" in dialogues[0]
        assert r"\c&H000000FF" not in dialogues[1]  # 第二行拿回默认色

    def test_每条字幕都带定位标签(self):
        doc = build(self._lines(), SubtitleStyle(), (1080, 1920), FPS)
        # 1080 宽的正中 = 540；垂直中心用实测的默认值 1347
        assert doc.content.count(r"{\pos(540,1347)\an5}") == 2

    def test_定位靠行内标签不靠Style的MarginV(self):
        # 两者同名会打架（实测过），所以 Style 里的 MarginV 固定写 0
        doc = build(self._lines(), SubtitleStyle(), (1080, 1920), FPS)
        style_line = [l for l in doc.content.splitlines() if l.startswith("Style:")][0]
        assert style_line.endswith(",0,0,0,1")
