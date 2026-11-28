"""上传时给"该放哪个分类"的建议（人再改）。

单独一个文件：project.py 管"项目/分类长什么样"，这个只管"这次该归到哪"，
塞在一起就超 300 行了（AGENTS §2.2）。

**不额外调模型**：素材画像里已经带了"AI 觉得更像哪个分类"（suggested_category）；
没有就按画面文字和分类说明匹配。挑不准返回空、让人自己选 —— 别瞎猜。
"""

from .project import Project


def suggest_category(project: Project, suggested: str,
                     hints: list[str] | tuple[str, ...] = ()) -> tuple[str, str]:
    """给上传的素材建议分类（人再改，系统不会自动定）。

    AI 在画像里给了 suggested_category 且确实存在 → 直接用；
    否则按画面文字和分类说明匹配，挑不准返回空、让人自己选。
    """
    if suggested and project.is_category(suggested):
        return (suggested, f"AI 觉得画面更像「{suggested}」")
    return _by_text(project, hints, "按画面文字匹配分类")


def _by_text(project: Project, hints, reason: str) -> tuple[str, str]:
    text = "".join(str(item) for item in hints)
    scored = sorted(((_overlap(text, item.name + item.note), item.name)
                     for item in project.categories), reverse=True)
    if not scored or scored[0][0] <= 0:
        return ("", reason)
    if len(scored) > 1 and scored[1][0] == scored[0][0]:
        return ("", reason + "；有多个分类同样接近，得自己选")
    return (scored[0][1], reason + "，更像这一类")


def _overlap(text: str, other: str) -> int:
    """两段文字有多少个相同的二字词。够用来区分"带学员/助教"这种近义分类。"""
    left = {text[index:index + 2] for index in range(len(text) - 1)}
    right = {other[index:index + 2] for index in range(len(other) - 1)}
    return len(left & right)
