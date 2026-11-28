"""自动配镜：把相邻太短的空镜段并成一段（剪辑思维：别一秒切一刀）。"""

from server.domain.video.plan import merge_short_segments


def _piece(start: int, end: int, asset: str = "a") -> dict:
    return {"asset_id": asset, "filename": asset + ".mp4", "category": "",
            "category_short": "", "start_frame": start, "end_frame": end,
            "start_sec": round(start / 30, 2), "end_sec": round(end / 30, 2),
            "src_in_frame": 0}


def _segment(start: int, end: int, script: str, asset: str = "a") -> dict:
    return {
        "start_frame": start, "end_frame": end,
        "start_sec": round(start / 30, 2), "end_sec": round(end / 30, 2),
        "duration_sec": round((end - start) / 30, 2),
        "script": script, "scene": "画面", "strategy": "", "mode": "测试",
        "category": "分类", "category_short": "分类", "reading": {},
        "picks": [], "pieces": [_piece(start, end, asset)],
    }


def _plan(*segments) -> dict:
    return {"project": "普拉提", "total_frames": 2100, "fps": 30.0,
            "segments": list(segments)}


class TestMergeShortSegments:
    def test_三个短段并成一段(self):
        plan = _plan(
            _segment(1148, 1182, "普拉提不用跑 不用跳", "长素材"),
            _segment(1182, 1200, "更不会伤关节", "短素材"),
            _segment(1200, 1223, "更不会伤关节", "短素材2"),
        )

        merged = merge_short_segments(plan)["segments"]

        assert len(merged) == 1
        assert (merged[0]["start_frame"], merged[0]["end_frame"]) == (1148, 1223)
        assert merged[0]["script"] == "普拉提不用跑 不用跳，更不会伤关节"
        assert merged[0]["pieces"][0]["asset_id"] == "长素材"

    def test_合并后不超过最长限制(self):
        plan = _plan(
            _segment(0, 30, "A"),
            _segment(30, 60, "B"),
            _segment(60, 90, "C"),
            _segment(90, 120, "D"),
        )

        merged = merge_short_segments(plan, min_sec=1.2, max_sec=2.0)["segments"]

        assert len(merged) == 2
        assert merged[0]["end_frame"] == 60
        assert merged[1]["end_frame"] == 120

    def test_不连续不动(self):
        plan = _plan(_segment(0, 20, "A"), _segment(30, 50, "B"))

        merged = merge_short_segments(plan)["segments"]

        assert len(merged) == 2

    def test_已经够长不动(self):
        plan = _plan(_segment(0, 60, "A"), _segment(60, 120, "B"))

        merged = merge_short_segments(plan)["segments"]

        assert len(merged) == 2

    def test_幂等(self):
        plan = _plan(_segment(0, 20, "A"), _segment(20, 40, "B"))

        once = merge_short_segments(plan)
        twice = merge_short_segments(once)

        assert once["segments"] == twice["segments"]

    def test_素材太短时保留多片(self):
        left = _segment(0, 20, "A", "极短素材")
        left["pieces"] = [_piece(0, 10, "a"), _piece(10, 20, "b")]
        right = _segment(20, 40, "B", "另一个极短素材")
        right["pieces"] = [_piece(20, 30, "c"), _piece(30, 40, "d")]
        plan = _plan(left, right)

        merged = merge_short_segments(plan)["segments"]

        assert len(merged) == 1
        assert len(merged[0]["pieces"]) == 4
