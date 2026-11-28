"""批量抽帧必须和逐帧抽帧像素一致（否则字幕样式会悄悄变）。"""

import numpy as np
import pytest

from server.infra.subtitle.frame_sampling import _read_batch, _read_frame
from server.infra.subtitle.measure_options import MeasureOptions

OPTIONS = MeasureOptions()
FPS = 30


@pytest.mark.render
def test_批量抽帧和逐帧抽帧像素一致(clip_factory):
    video = clip_factory("抽帧核对.mp4", "CC0000", 30)
    canvas = (240, 320)
    frames = [0, 3, 7, 12, 20, 29]

    batch = _read_batch(str(video), frames, canvas, OPTIONS)

    assert batch is not None, "批量抽帧失败了，应该退回逐帧路径"
    for index, frame in enumerate(frames):
        single = _read_frame(str(video), frame, canvas, FPS, OPTIONS)
        assert np.array_equal(batch[index], single), f"第 {frame} 帧不一致"
