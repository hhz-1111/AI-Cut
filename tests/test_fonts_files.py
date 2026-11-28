"""字体文件路径映射：每个 label 都要指向 assets/fonts 里真实存在的文件。

用户实测反馈"下拉选了字体但不变"，根因就是浏览器预览拿不到字体文件。
文件路径写错不会报错，只会静默退回系统字体 —— 所以这里逐个钉死。
"""

from pathlib import Path

from server.domain.subtitle import available_fonts

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS_FONTS = REPO_ROOT / "assets" / "fonts"

#: 文件名不能照着字体家族名推的那几个（少一个 o 的坑）。
_EXPECTED_FILES = {
    "特黑体": "SourceHanSansCN-Heavy.otf",
    "思源黑体": "_思源黑体SourceHanSansCN-Bold.otf",
    "OPPO Sans L": "OPPOSANS-L.TTF",
    "OPPO Sans R": "OPPOSANS-R.TTF",
    "OPPO Sans M": "OPPOSANS-M.TTF",
    "OPPO Sans B": "OPPOSANS-B.TTF",
    "OPPO Sans H": "OPPOSANS-H.TTF",
    "字由·大字报": "HelloFont/Hellofont ID DaZiBao.ttf",
    "字由·烈金体": "HelloFont/Hellofont ID LieJinTi.ttf",
    "字由·优企体": "HelloFont/HelloFont ID YouQiTi.ttf",
}


def test_每个字体都有文件路径():
    missing = [choice.label for choice in available_fonts() if not choice.file]
    assert not missing, f"这些字体没登记文件：{missing}"


def test_每个字体文件都真实存在且可读():
    for choice in available_fonts():
        path = ASSETS_FONTS / choice.file
        # 字由那批是商用字体，开源/纯净仓库不带；老工程仍能按名字解析，
        # 真要用时把文件放回 assets/fonts/HelloFont/ 即可。
        if choice.file.startswith("HelloFont/") and not path.is_file():
            continue
        assert path.is_file(), f"字体文件不存在：{choice.label} → {choice.file}"
        assert path.stat().st_size > 0


def test_文件路径是相对路径不许穿越():
    for choice in available_fonts():
        path = Path(choice.file)
        assert not path.is_absolute()
        assert ".." not in path.parts


def test_特殊文件名按真实文件写():
    by_label = {choice.label: choice.file for choice in available_fonts()}

    for label, filename in _EXPECTED_FILES.items():
        assert by_label[label] == filename, f"{label} 的文件名不对"


def test_HelloFont那批的文件名是逐条写死的():
    """大字报/烈金体的文件名是 Hellofont（少一个 o），不能按代号推。"""
    files = {choice.label: choice.file for choice in available_fonts()}

    assert files["字由·大字报"].startswith("HelloFont/Hellofont ID ")
    assert files["字由·烈金体"].startswith("HelloFont/Hellofont ID ")
    assert files["字由·优企体"].startswith("HelloFont/HelloFont ID ")
