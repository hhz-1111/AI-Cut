"""短空镜（<1.2 秒）的处理规则：能并进邻段就并，并不了就丢掉。

用户 2026-11-22 拍板：检测出来的空镜 < 1.2 秒并入相邻空镜段，>= 1.2 秒保留。
并的关键是两段之间的空隙：空隙大说明中间是口播，盖上去会把讲话盖掉。
这里只测纯规则（假区间/假镜头），不碰模型和文件。
"""

from server.domain.video import DetectionConfig, Shot, detect_brolls
from server.domain.video.brolls import BrollInterval, _merge_short_intervals

FPS = 30


def interval(start: int, end: int, confidence: float = 0.9,
             shots: int = 1, reasons: list[str] | None = None) -> BrollInterval:
    return BrollInterval(start_frame=start, end_frame=end, confidence=confidence,
                         shots=shots, reasons=list(reasons or []))


def shots_of(*spans: tuple[int, int]) -> list[Shot]:
    return [Shot(start_frame=start, end_frame=end) for start, end in spans]


def spans(items) -> list[tuple[int, int]]:
    return [(item.start_frame, item.end_frame) for item in items]


class TestMergeRules:
    """纯函数：吃区间 + 配置 + fps，吐新区间（不碰文件）。"""

    def test_并入空隙更小的一侧(self):
        # 左空隙 6 帧（0.2s）、右空隙 12 帧（0.4s），都 <= 0.5s → 并空隙小的左边
        result = _merge_short_intervals(
            [interval(100, 160), interval(166, 190), interval(202, 262)],
            DetectionConfig(), FPS)

        assert spans(result) == [(100, 190), (202, 262)]

    def test_两边空隙都太大就丢掉(self):
        # 两边空隙都是 30 帧（1s）> 0.5s：中间是口播，不能盖 → 短段丢掉（保留原片）
        result = _merge_short_intervals(
            [interval(100, 160), interval(190, 214), interval(244, 304)],
            DetectionConfig(), FPS)

        assert spans(result) == [(100, 160), (244, 304)]

    def test_够长的区间原样保留(self):
        # 39 帧 = 1.3s >= 1.2s：哪怕孤零零一个也不动
        result = _merge_short_intervals([interval(100, 139)], DetectionConfig(), FPS)

        assert spans(result) == [(100, 139)]

    def test_阈值卡在1点2秒_差一帧就算短(self):
        assert spans(_merge_short_intervals(
            [interval(100, 136)], DetectionConfig(), FPS)) == [(100, 136)]
        assert _merge_short_intervals([interval(100, 135)], DetectionConfig(), FPS) == []

    def test_合并后超过四秒就不并(self):
        # 左边已经 4.0s，再并短段就 5s：超过上限，宁可丢掉短段
        result = _merge_short_intervals(
            [interval(100, 220), interval(226, 250)], DetectionConfig(), FPS)

        assert spans(result) == [(100, 220)]

    def test_两段紧挨着就合并(self):
        # 空隙 0：同一段动作被误切成了两段，接回去
        result = _merge_short_intervals(
            [interval(100, 160), interval(160, 184)], DetectionConfig(), FPS)

        assert spans(result) == [(100, 184)]
        assert result[0].shots == 2

    def test_25fps_阈值按25帧换算(self):
        # 25fps：1.2s = 30 帧，20 帧的段（0.8s）算短；空隙 6 帧（0.24s）可并
        result = _merge_short_intervals(
            [interval(100, 150), interval(156, 176), interval(188, 238)],
            DetectionConfig(), 25)

        assert spans(result) == [(100, 176), (188, 238)]


class TestDetectBrolls:
    """端到端：滞回拼出区间之后，再过短空镜规则。"""

    def test_端到端_短空镜并入空隙小的一侧(self):
        result = detect_brolls(
            shots_of((100, 160), (160, 166), (166, 190), (190, 202), (202, 262)),
            [0.9, 0.1, 0.95, 0.1, 0.8],
            ["演示", "", "另一个动作", "", "演示"],
            DetectionConfig(), FPS)

        assert spans(result) == [(100, 190), (202, 262)]
        assert result[0].confidence == 0.95
        assert result[0].shots == 2
        assert result[0].reasons == ["演示", "另一个动作"]

    def test_端到端_没有邻居可并就保留原片(self):
        # 一个 0.8s 的空镜夹在两段口播中间：结果里不能出现它（原片留着）
        result = detect_brolls(
            shots_of((100, 160), (166, 190), (196, 256)),
            [0.1, 0.9, 0.1], ["", "短空镜", ""],
            DetectionConfig(), FPS)

        assert result == []

    def test_端到端_1点3秒原样保留(self):
        result = detect_brolls(shots_of((100, 139)), [0.9], ["动作"],
                               DetectionConfig(), FPS)

        assert spans(result) == [(100, 139)]

    def test_端到端_合并后超四秒就不并(self):
        result = detect_brolls(
            shots_of((100, 220), (220, 226), (226, 250)),
            [0.9, 0.1, 0.9], ["长动作", "", "短动作"],
            DetectionConfig(), FPS)

        assert spans(result) == [(100, 220)]
        assert result[0].shots == 1

    def test_端到端_25fps(self):
        result = detect_brolls(
            shots_of((100, 150), (150, 156), (156, 176), (176, 188), (188, 238)),
            [0.9, 0.1, 0.95, 0.1, 0.9],
            ["a", "", "b", "", "a"],
            DetectionConfig(), 25)

        assert spans(result) == [(100, 176), (188, 238)]
