"""分段规则（beats.py）的单测：只看纯函数，不碰 IO。

守住的是方案里最容易错的几条：只在原片区间内部切、不切半句、目标 2 句 / 硬上限 4 句、
无字幕退化、模式开关。
"""

from server.domain.video.beats import (
    SEGMENT_VERSION,
    SegmentConfig,
    check_source_invariants,
    count_lines,
    split_units_by_lines,
)
from server.domain.video.script import Caption
from server.domain.video.style import StyleUnit

FPS = 30.0


def unit(start: int, frames: int, strategy: str = "利益点", scene: str = "对镜展示") -> StyleUnit:
    return StyleUnit(text="", scene=scene, strategy=strategy, frames=frames,
                     start_frame=start)


def caption(start: int, frames: int, text: str = "一句话") -> Caption:
    return Caption(start_frame=start, end_frame=start + frames, text=text)


def test_版本号存在且非空():
    assert SEGMENT_VERSION


def test_配置默认是老行为_shot():
    settings = SegmentConfig()
    assert settings.mode == "shot"
    assert settings.target_lines == 2
    assert settings.hard_max_lines == 4


def test_配置解析坏值不炸且会夹紧():
    settings = SegmentConfig.from_mapping({
        "mode": "SENTENCE", "target_lines": 99, "min_lines": 3,
        "max_lines": 1, "hard_max_lines": 0,
        "min_line_sec": -1, "min_segment_sec": "x",
    })
    assert settings.mode == "sentence"
    assert settings.target_lines == 8
    assert settings.min_lines == 3
    assert settings.max_lines == 3
    assert settings.hard_max_lines == 3
    assert settings.min_line_sec == 0.0
    assert settings.min_segment_sec == 1.2


def test_shot模式原样返回():
    units = [unit(0, 300)]
    pieces, counts = split_units_by_lines(
        units, [caption(0, 90), caption(90, 90), caption(180, 90)], FPS,
        SegmentConfig(mode="shot"))
    assert pieces == units
    assert counts == {0: 3}


def test_按两句切并把余数留给前面():
    # 5 条字幕（各 90 帧 = 3 秒），区间 0-600：应为 2+2+1，最后 1 句够长单独成段
    captions = [caption(index * 90, 90) for index in range(5)]
    pieces, counts = split_units_by_lines([unit(0, 450)], captions, FPS,
                                          SegmentConfig(mode="sentence"))
    assert [piece.start_frame for piece in pieces] == [0, 180, 360]
    assert [piece.frames for piece in pieces] == [180, 180, 90]
    assert counts == {0: 2, 180: 2, 360: 1}


def test_余数太短就并进前一组变三句():
    # 前两组各 90 帧（3 秒），最后一组只有 30 帧（1 秒）< 1.5 秒 → 并进前一组
    captions = [caption(0, 90), caption(90, 90), caption(180, 30)]
    pieces, counts = split_units_by_lines([unit(0, 210)], captions, FPS,
                                          SegmentConfig(mode="sentence"))
    assert len(pieces) == 1
    assert counts == {0: 3}


def test_区间首尾的半句被丢掉_但区间本身要盖满():
    # 区间 100-400；0-120 和 360-500 的句子跨出区间 → 不算句数，
    # 但首尾那几帧必须补进最近的一段（否则成片里空镜之间会闪原片）
    captions = [caption(0, 120), caption(120, 120), caption(240, 120), caption(360, 140)]
    pieces, counts = split_units_by_lines([unit(100, 300)], captions, FPS,
                                          SegmentConfig(mode="sentence"))
    assert pieces[0].start_frame == 100
    assert pieces[-1].start_frame + pieces[-1].frames == 400
    assert [piece.start_frame for piece in pieces] == [100]
    assert counts == {100: 2}


def test_没有带字字幕时原样返回():
    pieces, counts = split_units_by_lines(
        [unit(0, 300)], [caption(0, 90, ""), caption(90, 90, "")], FPS,
        SegmentConfig(mode="sentence"))
    assert pieces[0].start_frame == 0 and pieces[0].frames == 300
    assert counts == {0: 0}


def test_子段继承原片大类与画面描述():
    captions = [caption(0, 90), caption(90, 90)]
    pieces, _ = split_units_by_lines([unit(0, 180, strategy="痛点", scene="肩颈")],
                                     captions, FPS, SegmentConfig(mode="sentence"))
    assert len(pieces) == 1
    assert pieces[0].strategy == "痛点"
    assert pieces[0].scene == "肩颈"
    assert pieces[0].text == "一句话，一句话"


def test_三句段太长且末句够长就拆成二加一():
    # 3 条各 60 帧（2 秒）：共 6 秒 > 4.5 秒，最后一句 2 秒 ≥1.5 → 2+1
    captions = [caption(0, 60), caption(60, 60), caption(120, 60)]
    settings = SegmentConfig(mode="sentence", target_lines=3, max_lines=3)
    pieces, counts = split_units_by_lines([unit(0, 180)], captions, FPS, settings)
    assert [counts[piece.start_frame] for piece in pieces] == [2, 1]


def test_不变量_区间内通过():
    problems = check_source_invariants([(0, 300)], [unit(30, 120), unit(150, 120)])
    assert problems == []


def test_不变量_跨区间或越界要报():
    assert check_source_invariants([(0, 300)], [unit(250, 100)])
    assert check_source_invariants([(0, 200), (200, 400)], [unit(150, 100)])
    assert check_source_invariants([(0, 300)], [unit(0, 0)])


def test_句子计数只数带字的():
    captions = [caption(0, 90), caption(90, 90, ""), caption(180, 90)]
    assert count_lines(captions, 0, 270) == 2
    assert count_lines(captions, 0, 90) == 1


# ---------- 块内切素材片（intervals 路径） ----------

def block(start: int, end: int):
    from types import SimpleNamespace
    return SimpleNamespace(start_frame=start, end_frame=end)


def captions_every(seconds: float, count: int, start: int = 0,
                   fps: float = FPS):
    """每秒一条上屏，内容各不相同（相似度低，不会被当成同文合并）。"""
    phrases = ["今天我们来练习", "一个非常重要的动作", "大家跟我一起做",
               "先感受一下腰腹", "然后慢慢起来", "不要憋气保持呼吸",
               "再来一次试试", "注意肩膀别耸", "最后停住三秒", "好结束放松"]
    step = int(seconds * fps)
    return [caption(start + index * step, step, phrases[index % len(phrases)])
            for index in range(count)]


class TestBlockSplit:
    def test_13点5秒的块切成三条且首尾相接(self):
        # 真实数据：568-972 = 404 帧 @30fps ≈ 13.5 秒，每 1 秒一条上屏
        captions = captions_every(1.0, 13, start=568)
        pieces, counts = split_units_by_lines(
            [unit(568, 404)], captions, FPS, SegmentConfig(mode="sentence"),
            intervals=[block(568, 972)])

        assert len(pieces) == 3
        assert pieces[0].start_frame == 568
        assert pieces[-1].start_frame + pieces[-1].frames == 972
        for left, right in zip(pieces, pieces[1:]):
            assert left.start_frame + left.frames == right.start_frame
        assert sum(piece.frames for piece in pieces) == 404
        assert all(piece.frames >= 2 * FPS for piece in pieces)

    def test_块字段带上原片区间和句数(self):
        pieces, counts = split_units_by_lines(
            [unit(568, 404)], captions_every(1.0, 13, start=568), FPS,
            SegmentConfig(mode="sentence"), intervals=[block(568, 972)])

        for piece in pieces:
            assert (piece.block_start_frame, piece.block_end_frame) == (568, 972)
            assert piece.sentence_count >= 1
        # 为了守住 4.5 秒上限，句子边界不可行时会按帧均分，切点可能落在句子中间；
        # sentence_count 的"跨分界句子两边各算一次"是设计口径，所以总数会 ≥ 行数。
        assert sum(counts.values()) >= 13

    def test_四到八秒的块切两条(self):
        pieces, _ = split_units_by_lines(
            [unit(0, 180)], captions_every(1.0, 6), FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 180)])

        assert [piece.frames for piece in pieces] == [90, 90]

    def test_不足四秒的块只能一条(self):
        pieces, _ = split_units_by_lines(
            [unit(0, 105)], captions_every(1.0, 3), FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 105)])

        assert len(pieces) == 1
        assert pieces[0].frames == 105

    def test_超过八秒的块切三条(self):
        pieces, _ = split_units_by_lines(
            [unit(0, 270)], captions_every(1.0, 9), FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 270)])

        assert len(pieces) == 3
        assert all(piece.frames == 90 for piece in pieces)

    def test_句子边界可行时切点仍落在句子起点(self):
        # 431 帧（568–999 ≈14.37s，用户验收的真实病例）：新规则切 4 条，
        # 这个长度有可行的句子切法，切点仍应落在句子起点、且每条 ≤4.5 秒。
        captions = captions_every(1.0, 15, start=568)
        sentence_starts = {568 + index * 30 for index in range(15)}
        pieces, _ = split_units_by_lines(
            [unit(568, 431)], captions, FPS, SegmentConfig(mode="sentence"),
            intervals=[block(568, 999)])

        assert len(pieces) == 4
        assert all(piece.frames <= 4.5 * FPS for piece in pieces)
        assert all(piece.start_frame in sentence_starts for piece in pieces[1:])

    def test_切点跨镜头_一个块内可以跨过镜头边界(self):
        """打标单元是两个镜头，但块内切素材片要跨镜头按句子切。"""
        captions = captions_every(1.0, 9)
        pieces, _ = split_units_by_lines(
            [unit(0, 135), unit(135, 135)], captions, FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 270)])

        assert len(pieces) == 3
        # 第二片的起点在第一个镜头之后、第二个镜头内部 —— 说明没有被镜头边界卡住
        assert pieces[1].start_frame == 90
        assert pieces[1].strategy == "利益点"

    def test_模型分组后切点落在分组后的句子起点(self):
        captions = captions_every(1.0, 12)
        # 每两句一组 → 句子起点是第 1/3/5/7/9/11 条；12 秒块切 3 条、每条 4 秒
        grouper = lambda texts: [[1, 2], [3, 4], [5, 6], [7, 8], [9, 10], [11, 12]]
        pieces, _ = split_units_by_lines(
            [unit(0, 360)], captions, FPS, SegmentConfig(mode="sentence"),
            intervals=[block(0, 360)], grouper=grouper)

        assert [piece.start_frame for piece in pieces] == [0, 120, 240]
        assert [piece.sentence_count for piece in pieces] == [2, 2, 2]

    def test_块里没字幕时按帧均分切(self):
        """没有可读字幕时没有句子/行边界，但 4~8 秒的块仍然切成 2 条。"""
        pieces, counts = split_units_by_lines(
            [unit(0, 180)], [caption(0, 90, ""), caption(90, 90, "")], FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 180)])

        assert [piece.frames for piece in pieces] == [90, 90]
        assert counts == {0: 0, 90: 0}

    def test_四到八秒的块切不出两条二秒的边界就按帧均分(self):
        """真实数据 227-383（5.2 秒）：行边界在 1.17 / 3.33 秒处，两条都 ≥2 秒做不到，
        按帧均分切成 2×2.6 秒（内部切换点允许不落字幕边界 —— 字幕是整块连续烧的）。"""
        captions = [caption(186, 39, "你空腹的时候去"),      # 跨块首
                    caption(225, 37, "练习美体普拉提"),
                    caption(262, 65, "就算只是运动20分钟"),
                    caption(327, 56, "也比跑步跳操还有用")]
        pieces, _ = split_units_by_lines(
            [unit(227, 156)], captions, FPS, SegmentConfig(mode="sentence"),
            intervals=[block(227, 383)])

        assert len(pieces) == 2
        assert [piece.frames for piece in pieces] == [78, 78]
        assert sum(piece.frames for piece in pieces) == 156

    def test_均分不会切出短于两秒的条(self):
        # 4.1 秒块：按目标切 2 条，各 61/62 帧（都 ≥60）
        pieces, _ = split_units_by_lines(
            [unit(0, 123)], captions_every(1.0, 4), FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 123)])

        assert len(pieces) == 2
        assert all(piece.frames >= 2 * FPS for piece in pieces)

    def test_不足四秒的块不切成两条(self):
        # 3.9 秒块：两条都 ≥2 秒放不下，保持 1 条
        pieces, _ = split_units_by_lines(
            [unit(0, 117)], captions_every(1.0, 3), FPS,
            SegmentConfig(mode="sentence"), intervals=[block(0, 117)])

        assert len(pieces) == 1
        assert pieces[0].frames == 117

    def test_句子只有一条横跨整块时退回按行边界切(self):
        captions = captions_every(1.0, 6)
        grouper = lambda texts: [[1, 2, 3, 4, 5, 6]]   # 整块就一句
        pieces, _ = split_units_by_lines(
            [unit(0, 180)], captions, FPS, SegmentConfig(mode="sentence"),
            intervals=[block(0, 180)], grouper=grouper)

        assert len(pieces) == 2
        assert [piece.frames for piece in pieces] == [90, 90]
        assert all(piece.sentence_count == 1 for piece in pieces)

    def test_不传_intervals_保持老行为(self):
        captions = captions_every(1.0, 9)
        old, old_counts = split_units_by_lines(
            [unit(0, 270)], captions, FPS, SegmentConfig(mode="sentence"))

        assert all(piece.block_start_frame == 0 for piece in old)
        assert all(piece.block_end_frame == 0 for piece in old)
        assert old_counts  # 老结果一样带句数

    def test_多个块各切各的_互不影响(self):
        captions = captions_every(1.0, 12)
        pieces, _ = split_units_by_lines(
            [unit(0, 270), unit(400, 90)], captions, FPS,
            SegmentConfig(mode="sentence"),
            intervals=[block(0, 270), block(400, 490)])

        first = [piece for piece in pieces if piece.block_start_frame == 0]
        second = [piece for piece in pieces if piece.block_start_frame == 400]
        assert len(first) == 3 and len(second) >= 1
        assert all(piece.start_frame >= 400 for piece in second)

