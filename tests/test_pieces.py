"""切素材片：单条硬上限 4.5 秒、长块允许切 4 条（2026-11-20 用户验收的切镜 BUG）。

真实病例 prj_b6073c6d7841：块 794–1225（431 帧 @30fps ≈14.37s）被切成
144/143/144 帧（4.80/4.77/4.80s），超过 4.5 秒上限。修完必须切成 4 条、每条 ≤4.5s。
"""

from server.domain.video.beats import SegmentConfig, split_units_by_lines
from server.domain.video.pieces import PIECE_MAX_SEC, PIECE_MIN_SEC, PIECE_TARGET_SEC
from server.domain.video.script import Caption
from server.domain.video.style import StyleUnit

FPS = 30.0
#: 30fps 下：4.5s=135 帧上限、2.0s=60 帧下限
MAX_FRAMES = int(PIECE_MAX_SEC * FPS)
MIN_FRAMES = round(PIECE_MIN_SEC * FPS)

PHRASES = ["今天我们来练习", "一个非常重要的动作", "大家跟我一起做",
           "先感受一下腰腹", "然后慢慢起来", "不要憋气保持呼吸",
           "再来一次试试", "注意肩膀别耸", "最后停住三秒", "好结束放松"]


def unit(start: int, frames: int, strategy: str = "利益点",
         scene: str = "对镜展示") -> StyleUnit:
    return StyleUnit(text="", scene=scene, strategy=strategy, frames=frames,
                     start_frame=start)


def caption(start: int, frames: int, text: str = "一句话") -> Caption:
    return Caption(start_frame=start, end_frame=start + frames, text=text)


def captions_every(seconds: float, count: int, start: int = 0, fps: float = FPS):
    step = int(seconds * fps)
    return [caption(start + index * step, step, PHRASES[index % len(PHRASES)])
            for index in range(count)]


def block(start: int, end: int):
    from types import SimpleNamespace
    return SimpleNamespace(start_frame=start, end_frame=end)


def split(block_start: int, block_end: int, captions, fps: float = FPS,
          grouper=None):
    return split_units_by_lines(
        [unit(block_start, block_end - block_start)], captions, fps,
        SegmentConfig(mode="sentence"),
        intervals=[block(block_start, block_end)], grouper=grouper)


def assert_pieces(pieces, block_start: int, block_end: int,
                  max_frames: int = MAX_FRAMES,
                  min_frames: int = MIN_FRAMES) -> None:
    """所有条盖满整块、首尾相接、2.0≤每条≤4.5 秒、块字段一致。"""
    assert pieces[0].start_frame == block_start
    assert pieces[-1].start_frame + pieces[-1].frames == block_end
    assert sum(piece.frames for piece in pieces) == block_end - block_start
    for left, right in zip(pieces, pieces[1:]):
        assert left.start_frame + left.frames == right.start_frame
    for piece in pieces:
        assert min_frames <= piece.frames <= max_frames
        assert (piece.block_start_frame, piece.block_end_frame) == (
            block_start, block_end)


def test_上限改成4点5秒_目标不变():
    assert PIECE_MAX_SEC == 4.5
    assert PIECE_TARGET_SEC == 4.0
    assert PIECE_MIN_SEC == 2.0


class TestRealCase:
    """用户验收的真实块 794–1225（431 帧 / 14.37s）。"""

    def test_切4条且每条不超过45秒(self):
        pieces, _ = split(794, 1225, captions_every(1.0, 14, start=794))

        assert len(pieces) == 4
        assert_pieces(pieces, 794, 1225)
        assert all(piece.frames / FPS <= PIECE_MAX_SEC for piece in pieces)

    def test_切点仍落在句子起点(self):
        captions = captions_every(1.0, 14, start=794)
        sentence_starts = {794 + index * 30 for index in range(14)}

        pieces, _ = split(794, 1225, captions)

        assert all(piece.start_frame in sentence_starts for piece in pieces[1:])

    def test_没字幕也按帧均分切4条(self):
        pieces, _ = split(794, 1225, [caption(794, 30, ""), caption(824, 30, "")])

        assert len(pieces) == 4
        assert_pieces(pieces, 794, 1225)


class TestLongBlock:
    def test_13点5秒块仍切3条(self):
        pieces, _ = split(0, 405, captions_every(1.0, 14))

        assert len(pieces) == 3
        assert [piece.frames for piece in pieces] == [135, 135, 135]

    def test_13点47秒块不会留4点8秒(self):
        # 404 帧 = 13.4667s ≤13.5s：仍 3 条，但每条必须 ≤135 帧（4.5s）
        pieces, _ = split(0, 404, captions_every(1.0, 14))

        assert len(pieces) == 3
        assert_pieces(pieces, 0, 404)

    def test_18秒块切4条(self):
        pieces, _ = split(0, 540, captions_every(1.0, 18))

        assert len(pieces) == 4
        assert_pieces(pieces, 0, 540)

    def test_20秒块按ceil切5条(self):
        pieces, _ = split(0, 601, [])

        assert len(pieces) == 5
        assert_pieces(pieces, 0, 601)


class TestShortBlock:
    def test_不足四秒的一条(self):
        pieces, _ = split(0, 117, captions_every(1.0, 3))

        assert len(pieces) == 1
        assert pieces[0].frames == 117

    def test_四秒整切两条(self):
        pieces, _ = split(0, 120, captions_every(1.0, 4))

        assert len(pieces) == 2
        assert_pieces(pieces, 0, 120)

    def test_六秒切两条(self):
        pieces, _ = split(0, 180, captions_every(1.0, 6))

        assert [piece.frames for piece in pieces] == [90, 90]

    def test_八秒切两条(self):
        pieces, _ = split(0, 240, captions_every(1.0, 8))

        assert len(pieces) == 2
        assert_pieces(pieces, 0, 240)

    def test_九秒切三条(self):
        pieces, _ = split(0, 270, captions_every(1.0, 9))

        assert [piece.frames for piece in pieces] == [90, 90, 90]


class TestFrameRateRounding:
    def test_29点97帧率下按帧上限加一条(self):
        """404 帧 @29.97fps ≈13.48s：3 条每条 135 帧其实 4.504s，必须切 4 条。"""
        fps = 29.97
        max_frames = int(PIECE_MAX_SEC * fps)          # 134
        min_frames = round(PIECE_MIN_SEC * fps)        # 60

        pieces, _ = split(0, 404, [], fps=fps)

        assert len(pieces) == 4
        assert_pieces(pieces, 0, 404, max_frames=max_frames,
                      min_frames=min_frames)


class TestInvariants:
    def test_各种长度总帧不变且首尾相接(self):
        for frames in (120, 150, 180, 240, 270, 360, 404, 405, 406, 431, 470, 540, 601):
            pieces, _ = split(0, frames, [])

            assert pieces[0].start_frame == 0
            assert pieces[-1].start_frame + pieces[-1].frames == frames
            assert sum(piece.frames for piece in pieces) == frames
            for left, right in zip(pieces, pieces[1:]):
                assert left.start_frame + left.frames == right.start_frame
            if len(pieces) > 1:
                assert min(piece.frames for piece in pieces) >= MIN_FRAMES
                assert max(piece.frames for piece in pieces) <= MAX_FRAMES
