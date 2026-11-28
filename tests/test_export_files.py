"""把成片交付到用户文件夹：重名不覆盖、路径要校验、失败说人话。"""

import pytest

from server.infra.media.exports import ExportError, deliver


def _source(tmp_path) -> "object":
    target = tmp_path / "output.mp4"
    target.write_bytes(b"fake-mp4")
    return target


class TestDeliver:
    def test_放到目标文件夹并用用户起的名字(self, tmp_path):
        result = deliver(_source(tmp_path), tmp_path / "成片", "普拉提_成片")

        assert result["filename"] == "普拉提_成片.mp4"
        assert result["path"].endswith("普拉提_成片.mp4")
        assert result["renamed"] is False
        assert (tmp_path / "成片" / "普拉提_成片.mp4").is_file()

    def test_重名不覆盖自动加编号(self, tmp_path):
        folder = tmp_path / "成片"
        folder.mkdir()
        (folder / "成片.mp4").write_bytes(b"old")

        result = deliver(_source(tmp_path), folder, "成片")

        assert result["renamed"] is True
        assert result["filename"] == "成片 (2).mp4"
        assert (folder / "成片.mp4").read_bytes() == b"old"

    def test_相对路径要拦住(self, tmp_path):
        with pytest.raises(ExportError) as exc:
            deliver(_source(tmp_path), "成片", "a")

        assert "绝对路径" in str(exc.value)

    def test_目标是文件要拦住(self, tmp_path):
        target = tmp_path / "不是文件夹"
        target.write_bytes(b"x")

        with pytest.raises(ExportError) as exc:
            deliver(_source(tmp_path), target, "a")

        assert "不是文件夹" in str(exc.value)

    def test_没后缀自动补_mp4(self, tmp_path):
        result = deliver(_source(tmp_path), tmp_path / "成片", "名字")

        assert result["filename"] == "名字.mp4"

    def test_非法字符洗干净(self, tmp_path):
        result = deliver(_source(tmp_path), tmp_path / "成片", 'a|b?c*d')

        assert result["filename"] == "a_b_c_d.mp4"
