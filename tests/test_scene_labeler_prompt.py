"""原片打标提示词：两人同练场景要往"带学员/带练"判，不能都判成单人或素人。

用户 2026-11-08 报的："原片画面都写着两人做动作，为什么用了单人老师体式。"
这里守住提示词里那条人数规则，免得以后改提示词又丢。
"""

from server.infra.video import scene_labeler


def test_提示词版本已经包含人数规则():
    assert int(scene_labeler.PROMPT_VERSION) >= 3


def test_提示词要求两人同练优先带学员():
    prompt = scene_labeler.PROMPT
    assert "两个人一起做动作" in prompt
    assert "带学员" in prompt
    assert "素人体式" in prompt


def test_分类菜单只给顶层分类_打标不到子类():
    from server.domain.video.project import Category, Project
    project = Project(id="普拉提", categories=(
        Category("利益点", "身材", children=(Category("腰腹"), Category("手臂"))),))
    menu = scene_labeler.category_menu(project)
    assert "利益点" in menu
    assert "腰腹" not in menu
