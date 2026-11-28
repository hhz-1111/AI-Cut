"""空镜覆盖校验的纯函数测试（不碰 ffmpeg、不碰时间轴文件）。"""

from server.domain.render.models import BrollSpec
from server.domain.timeline import coverage


def _broll(start: int, end: int, broll_id: str = "br") -> BrollSpec:
    return BrollSpec(id=broll_id, material_id=f"mat@{start}",
                     start_frame=start, end_frame=end)


class TestParseBlocks:
    def test_读得懂_apply_存的字典写法(self):
        assert coverage.parse_blocks(
            [{"start_frame": 100, "end_frame": 160}]) == [(100, 160)]

    def test_读得懂_列表写法(self):
        assert coverage.parse_blocks([[100, 160], [200, 260]]) == [(100, 160), (200, 260)]

    def test_起止反了的块丢掉(self):
        assert coverage.parse_blocks([[160, 100]]) == []

    def test_没有块就是空(self):
        assert coverage.parse_blocks(None) == []


class TestCheckBrolls:
    def test_正常空镜不报(self):
        assert coverage.check_brolls([_broll(100, 160)], 600) == []

    def test_半开区间首尾相接不算重叠(self):
        brolls = [_broll(100, 160, "a"), _broll(160, 200, "b")]

        assert coverage.check_brolls(brolls, 600) == []

    def test_起止反了要报(self):
        codes = [item.code for item in coverage.check_brolls([_broll(160, 100)], 600)]

        assert codes == ["BROLL_BAD_RANGE"]

    def test_起点负数要报(self):
        codes = [item.code for item in coverage.check_brolls([_broll(-10, 100)], 600)]

        assert codes == ["BROLL_NEGATIVE_START"]

    def test_超出片长要报(self):
        codes = [item.code for item in coverage.check_brolls([_broll(500, 700)], 600)]

        assert codes == ["BROLL_OUT_OF_VIDEO"]
        assert "超出" in coverage.check_brolls([_broll(500, 700)], 600)[0].message

    def test_重叠要报(self):
        brolls = [_broll(100, 200, "a"), _broll(150, 260, "b")]
        issues = coverage.check_brolls(brolls, 600)

        assert [item.code for item in issues] == ["BROLL_OVERLAP"]
        assert "重叠 50 帧" in issues[0].message

    def test_一条包住另一条也能报重叠(self):
        brolls = [_broll(100, 300, "a"), _broll(150, 160, "b"), _broll(200, 260, "c")]
        codes = [item.code for item in coverage.check_brolls(brolls, 600)]

        assert codes.count("BROLL_OVERLAP") == 2


class TestCheckCoverage:
    def test_完全一致不报(self):
        blocks = [(100, 160)]
        brolls = [_broll(100, 130, "a"), _broll(130, 160, "b")]

        assert coverage.check_coverage(blocks, brolls) == []

    def test_少盖一截要报(self):
        issues = coverage.check_coverage([(100, 200)], [_broll(100, 160)])

        assert [item.code for item in issues] == ["BROLL_COVERAGE_HOLE"]
        assert "100~200" not in issues[0].message  # 只报缺的那截
        assert "160~200" in issues[0].message

    def test_盖到块外面要报(self):
        issues = coverage.check_coverage([(100, 200)], [_broll(100, 260)])

        assert "BROLL_COVERAGE_EXTRA" in [item.code for item in issues]

    def test_块之间本来就有的口播不算问题(self):
        """检测块之间是没被替换的原片，broll 在那里留空是正常的。"""
        blocks = [(100, 160), (200, 260)]
        brolls = [_broll(100, 160, "a"), _broll(200, 260, "b")]

        assert coverage.check_coverage(blocks, brolls) == []

    def test_一条空镜横跨两块要报(self):
        issues = coverage.check_coverage([(100, 160), (200, 260)], [_broll(100, 260)])

        assert "BROLL_SPANS_BLOCKS" in [item.code for item in issues]
        assert any("口播" in item.message for item in issues)
