"""架构守卫。

domain 是业务层，infra 是具体实现层。依赖只能单向：infra 可以 import domain，
domain **不许** import infra（AGENTS.md §2.4）。

这条规矩光写在文档里没有用 —— 谁哪天顺手在 domain 里 import 一个 ffmpeg 相关的东西，
跑测试照样是绿的。所以这里拿代码本身来查。

代价是毫秒级，查不出来说明改法不常见（比如 importlib 动态加载），那就人工 review。
"""

import ast
import importlib
from pathlib import Path

DOMAIN_DIR = Path(__file__).resolve().parent.parent / "apps" / "server" / "domain"


def _imported_names(path: Path) -> list[str]:
    """这个文件 import 了哪些模块。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")

    return names


def _reaches_infra(name: str) -> bool:
    stripped = name.lstrip(".")
    # 相对 import 里，退到顶层之后的绝对部分才算
    return stripped.startswith("infra") or "server.infra" in stripped


def test_领域层不许_import_基础设施层():
    offenders = [
        f"{path.name} → {name}"
        for path in DOMAIN_DIR.rglob("*.py")
        for name in _imported_names(path)
        if _reaches_infra(name)
    ]

    assert not offenders, "domain 里出现了指向 infra 的 import（依赖方向倒了）：\n" + "\n".join(offenders)


def test_领域层不许_import_ffmpeg_相关的东西():
    """domain 只描述"成片什么样"，具体怎么跑是 infra 的事。"""
    banned = ("subprocess", "server.infra", "ffmpeg", "ffprobe")
    offenders = [
        f"{path.name} → {name}"
        for path in DOMAIN_DIR.rglob("*.py")
        for name in _imported_names(path)
        if any(word in name for word in banned)
    ]

    assert not offenders, "domain 里出现了渲染引擎相关的东西：\n" + "\n".join(offenders)


def test_施工单只有一个类不是两份():
    """搬家的关键：旧地址必须是转发，不能是复制一份。

    复制出来的话两边会各自演化，改了一边另一边不生效 —— 那种 bug 最难查。
    """
    new_home = importlib.import_module("server.domain.render.models")
    old_home = importlib.import_module("server.infra.render.models")

    assert old_home.RenderPlan is new_home.RenderPlan
    assert old_home.COVER_CROP is new_home.COVER_CROP
    assert old_home.MAX_LOOP_TIMES is new_home.MAX_LOOP_TIMES
