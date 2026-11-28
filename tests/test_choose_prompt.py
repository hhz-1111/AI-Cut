"""配镜 chosen 提示词（3.4 软边界）：版本号、软约束措辞、渲染接口。

守三件事：
  · 提示词版本 6（改了措辞就必须升，否则 picks 缓存还拿老答案）；
  · 不再写"候选池只剩这个大类 / 不要跨大类挑"（soft 下候选已放宽，会自相矛盾）；
  · 软约束要写清"意图大类优先、画面更强可跨、但别跨到跑步/户外这类明显无关类"。
"""

from server.domain.video.materials import MaterialProfile
from server.infra.video import choose


def material(asset_id: str, group: str) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group=group, summary="对镜展示身材",
                           intents=("身材展示",), content_hash=asset_id, frames=120)


def test_提示词版本是6():
    assert choose.PROMPT_VERSION == "6"


def test_软约束写清楚_意图优先但画面更强可跨类():
    prompt = choose.PROMPT

    assert "只是加分项" in prompt
    assert "目标大类只是**优先**" in prompt or "不是围墙" in prompt
    assert "跨大类" in prompt


def test_不再写硬边界口径():
    prompt = choose.PROMPT

    assert "不要跨大类挑" not in prompt
    assert "候选池已经只剩" not in prompt
    assert "不能覆盖原片大类" not in prompt


def test_仍然禁止跨到跑步户外这类明显无关类():
    prompt = choose.PROMPT

    assert "别跨到明显无关的类" in prompt
    assert "户外运动" in prompt
    assert "跑步" in prompt


def test_候选渲染带编号_分类_画面和指导语():
    candidates = [material("a", "利益点/全身"), material("b", "对着手机练习")]
    text = choose.prompt_for("练完身材更好", candidates, 3, {},
                             hint="**文案意图**：利益点", examples="**规范里类似的话**：…")

    assert "1. [利益点/全身]" in text
    assert "2. [对着手机练习]" in text
    assert "最多 3 个" in text
    assert "**文案意图**：利益点" in text
    assert "**规范里类似的话**" in text


def test_picks_校验与编号还原():
    check = choose.picks_ok(2)
    assert check({"picks": [{"n": 1, "why": "对"}]}) is True
    assert check({"picks": [{"n": 3}]}) is False
    assert check({"picks": []}) is False

    picks = choose.picks_of({"picks": [{"n": 2, "why": "第二个最贴"},
                                       {"n": 2, "why": "重复"}]},
                            [material("a", "利益点"), material("b", "痛点")])
    assert [item.asset_id for item in picks] == ["b"]
    assert picks[0].why == "第二个最贴"
