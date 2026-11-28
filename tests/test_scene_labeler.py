"""原片场景打标提示词：按"这段在做什么"分类，不看在哪儿拍。

2026-11-20 用户验收：户外场地做普拉提/拉伸/展示身材/跟练，被标成「户外运动」，
候选池只剩跑步/广场舞。这里守住提示词里那条"看内容不看地点"的规则。
"""

from server.domain.video.project import Category, Project
from server.infra.video import scene_labeler


def test_提示词版本已升级到_4():
    assert int(scene_labeler.PROMPT_VERSION) >= 4


def test_提示词强调户外场地不等于户外运动():
    prompt = scene_labeler.PROMPT

    assert "不看在哪儿拍" in prompt
    assert "户外场地" in prompt
    assert "跑步" in prompt and "广场舞" in prompt


def test_提示词保留人数规则_两人同练判带学员():
    prompt = scene_labeler.PROMPT

    assert "两个人一起做动作" in prompt
    assert "带学员" in prompt
    assert "素人体式" in prompt
    assert "对着手机" in prompt


def test_提示词写了效果_跟练_动作教学优先级():
    prompt = scene_labeler.PROMPT

    assert "利益点" in prompt
    assert "身材变化" in prompt
    assert "跟着我练" in prompt
    assert "动作教学" in prompt


def test_分类菜单仍只给顶层分类和说明():
    project = Project(id="普拉提", categories=(
        Category("利益点", "展示身材变化、体态",
                 children=(Category("腰腹"), Category("手臂"))),))

    menu = scene_labeler.category_menu(project)

    assert "利益点" in menu and "展示身材变化" in menu
    assert "腰腹" not in menu
