"""字幕切换点：渐变换字要切开、静止不能切、入场缩放不能切成一堆碎片。

这里只喂合成的"字幕条"数组 —— 不碰 ffmpeg，纯算，毫秒级。
"""

import numpy as np

from server.infra.video.caption_track import (
    MIN_CAPTION_FRAMES,
    _tidy,
    find_caption_switches,
)

ROWS = 40
COLS = 96
TEXT_BAND = slice(16, 26)   # 字幕那一行大概占 10 行
BACKGROUND = 60
WHITE = 255


def glyphs(offset: int) -> np.ndarray:
    """一行"字"：隔一列亮、隔一列暗 —— 像白字描边，行内有足够横纹。"""
    pattern = np.zeros((ROWS, COLS), dtype=bool)
    for left in range(6 + offset, COLS - 6, 12):
        pattern[TEXT_BAND, left:left + 6] = True
    return pattern


def frame(pattern: np.ndarray, alpha: float = 1.0) -> np.ndarray:
    """背景 + 半透明白字。alpha 就是淡入淡出的进度。"""
    image = np.full((ROWS, COLS), BACKGROUND, dtype=np.float32)
    image[pattern] = BACKGROUND + alpha * (WHITE - BACKGROUND)
    return image.astype(np.uint8)


def still_clip(pattern: np.ndarray, count: int, seed: int = 0) -> list[np.ndarray]:
    """同一个字一直挂着，带一点压缩噪声（真实片子都是这样）。"""
    rng = np.random.default_rng(seed)
    return [np.clip(frame(pattern).astype(np.int16)
                    + rng.integers(-2, 3, frame(pattern).shape), 0, 255).astype(np.uint8)
            for _ in range(count)]


def test_渐变切换中间夹十几帧淡入淡出要切开():
    """前 20 帧一句、后 20 帧另一句，中间 12 帧一句淡出一句淡入。"""
    first, second = glyphs(0), glyphs(5)
    strips = [frame(first) for _ in range(20)]
    strips += [frame(first, alpha=1 - step / 6) for step in range(1, 7)]
    strips += [frame(second, alpha=step / 6) for step in range(1, 7)]
    strips += [frame(second) for _ in range(20)]

    found = find_caption_switches(np.array(strips))

    assert len(found) == 1, f"一次渐变只该切一刀，实际切了 {found}"
    assert 18 <= found[0] <= 35, f"切换点该落在过渡里，实际 {found[0]}"


def test_字幕一直不动就不切():
    strips = np.array(still_clip(glyphs(0), 80))
    assert find_caption_switches(strips) == []


def test_入场缩放动画只切一刀不切成一堆():
    """同一句字幕从很小放大进场（15 帧），然后停住 —— 是一段连续动画，不是好几次换字。"""
    pattern = glyphs(0)
    growing = []
    for step in range(15):
        scale = (step + 1) / 15
        scaled = np.zeros_like(pattern)
        width = max(int(round(36 * scale)), 2)
        left = (COLS - width) // 2
        scaled[TEXT_BAND, left:left + width] = True
        growing.append(frame(scaled))
    strips = np.array([np.full((ROWS, COLS), BACKGROUND, dtype=np.uint8) for _ in range(10)]
                      + growing
                      + [frame(pattern) for _ in range(25)])

    found = find_caption_switches(strips)

    assert len(found) <= 1, f"入场动画不该切出好几截，实际 {found}"
    if found:
        assert found[0] <= 30, f"切换点该在动画里/末尾，实际 {found[0]}"


def test_不到两帧的碎片扔掉():
    """连字都没看清的段不送模型、也不当一条字幕。"""
    assert MIN_CAPTION_FRAMES == 2
    assert _tidy([(0, 10), (10, 11), (11, 30)]) == [(0, 10), (11, 30)]


def test_起止完全相同的重复段只留一条():
    assert _tidy([(0, 10), (0, 10), (10, 20)]) == [(0, 10), (10, 20)]


def test_中间有间隔的两段不合并():
    """合并会让中间那几帧读到另一条字幕，时间轴就错位了 —— 宁可多一段。"""
    assert _tidy([(0, 10), (20, 30)]) == [(0, 10), (20, 30)]
