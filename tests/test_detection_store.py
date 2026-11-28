"""检测结果落盘 serde：字段必须完整、坏了要当缓存未命中。

落盘的意义是"重启不重跑"：如果读回来少了镜头/类别/警告，
界面和配镜会拿着半份结果跑，比不缓存更糟。所以这里对完整性盯得很死。
"""

import pytest

from server.domain.video import BrollInterval, DetectionResult, Shot
from server.infra.video.detection_store import from_dict, to_dict

FPS = 30.0
KIND_ACTION = "做动作"
KIND_TALKING = "讲话"


def sample(warnings: tuple[str, ...] = ()) -> DetectionResult:
    """一条片子的完整检测结果：4 个镜头，前两个换、后两个保留。"""
    return DetectionResult(
        total_frames=1200, total_shots=4, talking_shots=2,
        replaceable=[BrollInterval(start_frame=300, end_frame=600,
                                   confidence=0.95, shots=2,
                                   reasons=["做动作：画面描述", "其他：空镜"])],
        shots=(Shot(300, 600), Shot(600, 720), Shot(720, 900), Shot(900, 1200)),
        kinds=(KIND_ACTION, KIND_ACTION, KIND_TALKING, KIND_TALKING),
        scenes=("动作1", "动作2", "讲话1", "讲话2"),
        warnings=warnings)


class TestRoundTrip:
    def test_所有字段原样还原(self):
        result = sample(warnings=("有 2 个镜头模型没判稳，已按保留处理（没有换）",))

        back = from_dict(to_dict(result, FPS), FPS)

        assert back == result

    def test_落盘字典带齐每个字段(self):
        data = to_dict(sample(), FPS)

        assert data["total_frames"] == 1200
        assert data["replaceable"] == [{
            "start_frame": 300, "end_frame": 600, "confidence": 0.95,
            "shots": 2, "reasons": ["做动作：画面描述", "其他：空镜"]}]
        assert data["total_shots"] == 4
        assert data["talking_shots"] == 2
        assert data["shots"][0] == {"start_frame": 300, "end_frame": 600}
        assert data["kinds"] == [KIND_ACTION, KIND_ACTION, KIND_TALKING, KIND_TALKING]
        assert data["scenes"] == ["动作1", "动作2", "讲话1", "讲话2"]
        assert data["warnings"] == []
        # fps 一起存：缓存 key 里没有 fps，靠它校验帧号基准
        assert data["fps"] == FPS

    def test_没有警告时往返也正常(self):
        assert from_dict(to_dict(sample(), FPS), FPS).warnings == ()


class TestBadData:
    @pytest.mark.parametrize("bad", [None, [1, 2], "不是对象", 3])
    def test_根本不是字典(self, bad):
        assert from_dict(bad, FPS) is None

    @pytest.mark.parametrize("key", ["total_frames", "replaceable", "total_shots",
                                     "talking_shots", "shots", "kinds", "scenes",
                                     "warnings"])
    def test_缺字段当未命中(self, key):
        data = to_dict(sample(), FPS)
        del data[key]

        assert from_dict(data, FPS) is None

    def test_镜头和类别数量对不上(self):
        data = to_dict(sample(), FPS)
        data["kinds"] = data["kinds"][:2]

        assert from_dict(data, FPS) is None

    def test_镜头时间反了(self):
        data = to_dict(sample(), FPS)
        data["shots"][0]["end_frame"] = data["shots"][0]["start_frame"]

        assert from_dict(data, FPS) is None

    def test_空镜区间越界(self):
        data = to_dict(sample(), FPS)
        data["replaceable"][0]["end_frame"] = 99999

        assert from_dict(data, FPS) is None

    def test_类型不对(self):
        data = to_dict(sample(), FPS)
        data["total_shots"] = "四"

        assert from_dict(data, FPS) is None

    def test_fps_对不上就当未命中(self):
        """缓存 key 里没有 fps：换了帧率就来靠 fps 字段发现，旧的帧号不能再信。"""
        data = to_dict(sample(), FPS)

        assert from_dict(data, 25.0) is None
