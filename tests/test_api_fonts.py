"""字体接口：字体下拉列表 + 字体文件预览。

前端不能自己拼字体名 —— libass 认的是字体文件内部家族名（"Source Han Sans CN Heavy"），
不是界面上的"特黑体"；浏览器预览还需要文件本身，否则 @font-face 加载不到，
选了字体画面也不变（用户实测反馈过）。
"""

from pathlib import Path

from fastapi.testclient import TestClient

from server.api import create_app
from server.domain.subtitle import available_fonts, selectable_fonts
from server.infra.config import AppConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS_FONTS = REPO_ROOT / "assets" / "fonts"
#: OTF(CFF) / TTF / TTC 的文件头。字体文件坏了也能返回 200，所以这里看魔数。
FONT_SIGNATURES = (b"OTTO", b"\x00\x01\x00\x00", b"true", b"ttcf")


def client(tmp_path, fonts_dir=None) -> TestClient:
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output", fonts_dir=fonts_dir)
    return TestClient(create_app(config))


def font_file(client: TestClient, label: str):
    return client.get("/api/fonts/file", params={"label": label})


class TestFontList:
    def test_只返回团队字体(self, tmp_path):
        """下拉只给团队在用的字体；字由那批留给老工程解析，不进列表。"""
        response = client(tmp_path).get("/api/fonts")

        assert response.status_code == 200
        assert len(response.json()) == len(selectable_fonts())
        labels = [item["label"] for item in response.json()]
        assert "特黑体" in labels and "思源黑体" in labels
        assert not any(label.startswith("字由") for label in labels)

    def test_默认字体带内部名和说明(self, tmp_path):
        fonts = client(tmp_path).get("/api/fonts").json()

        default = next(item for item in fonts if item["label"] == "特黑体")
        assert default == {"label": "特黑体", "internal": "Source Han Sans CN Heavy",
                           "note": "默认，和剪映一致"}

    def test_列表结构保持三字段(self, tmp_path):
        fonts = client(tmp_path).get("/api/fonts").json()

        assert all(set(item) == {"label", "internal", "note"} for item in fonts)
        assert all(item["label"] and item["internal"] for item in fonts)

    def test_按实际字体文件过滤(self, tmp_path):
        """安装包只带部分字体时，下拉不能列缺文件的选项（选了会静默回落）。"""
        fonts_dir = tmp_path / "fonts"
        fonts_dir.mkdir()
        (fonts_dir / "OPPOSANS-H.TTF").write_bytes(b"stub")
        response = client(tmp_path, fonts_dir=fonts_dir).get("/api/fonts")

        assert response.status_code == 200
        assert [item["label"] for item in response.json()] == ["OPPO Sans H"]


class TestFontFile:
    def test_特黑体返回文件头和完整长度(self, tmp_path):
        response = font_file(client(tmp_path, ASSETS_FONTS), "特黑体")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("font/otf")
        assert response.content[:4] in FONT_SIGNATURES
        expected = ASSETS_FONTS / "SourceHanSansCN-Heavy.otf"
        assert len(response.content) == expected.stat().st_size

    def test_字体文件带长缓存(self, tmp_path):
        response = font_file(client(tmp_path, ASSETS_FONTS), "特黑体")

        assert "max-age=" in response.headers["cache-control"]

    def test_每个_label_都能取到自己的文件(self, tmp_path):
        test_client = client(tmp_path, ASSETS_FONTS)

        for choice in available_fonts():
            if not (ASSETS_FONTS / choice.file).is_file():
                continue  # 字由商用字体不随纯净仓库分发
            response = font_file(test_client, choice.label)
            assert response.status_code == 200, choice.label
            assert response.content[:4] in FONT_SIGNATURES, choice.label
            expected = (ASSETS_FONTS / choice.file).stat().st_size
            assert len(response.content) == expected, choice.label
            kind = "font/otf" if choice.file.lower().endswith(".otf") else "font/ttf"
            assert response.headers["content-type"].startswith(kind), choice.label

    def test_未知_label_给_404(self, tmp_path):
        response = font_file(client(tmp_path, ASSETS_FONTS), "不存在的字体")

        assert response.status_code == 404
        assert "没有" in response.json()["detail"]

    def test_空_label_给_404(self, tmp_path):
        assert font_file(client(tmp_path, ASSETS_FONTS), "").status_code == 404

    def test_路径穿越一律_404(self, tmp_path):
        test_client = client(tmp_path, ASSETS_FONTS)

        for label in ("../config/app.json", "..", "../../../etc/passwd",
                      "../assets/fonts/SourceHanSansCN-Heavy.otf",
                      "SourceHanSansCN-Heavy.otf"):
            response = font_file(test_client, label)
            assert response.status_code == 404, label
            assert "没有" in response.json()["detail"], label

    def test_没配字体目录给_404(self, tmp_path):
        response = font_file(client(tmp_path), "特黑体")

        assert response.status_code == 404
        assert "字体文件不在了" in response.json()["detail"]

    def test_字体目录里没有这个文件给_404(self, tmp_path):
        empty = tmp_path / "empty_fonts"
        empty.mkdir()
        response = font_file(client(tmp_path, empty), "特黑体")

        assert response.status_code == 404
        assert "字体文件不在了" in response.json()["detail"]
