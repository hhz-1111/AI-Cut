"""给原片空镜对「素材库分类」：用文本模型按这个项目的分类清单打标。

不用全局思路词表 —— 配镜时是从**这个项目、这些分类**里挑素材，
所以原片这一镜也该落到同一套分类名上（用户 2026-11-06 要求"从素材库的分类去匹配"）。

只发文字、不发图（画面描述是检测阶段已经拿到的），一条片子一次调用，很便宜。
"""

from ...domain.video.project import Project
from .vision import MODEL, ask_json

MAX_TOKENS = 2000

#: 提示词版本。改 PROMPT 就 +1 —— 整条分镜计划缓存靠它失效。
PROMPT_VERSION = "5"

PROMPT = """下面是一条口播视频里若干个原片空镜镜头。每个镜头都给了"当时在说的话"和"画面描述"。

请给每个镜头选一个**素材库分类**（原样照抄下面的分类名），以及这段画面**适合接什么话**（3~5 个短词）。

这个项目的素材库分类（只能从里面选）：
{menu}

只回一个 JSON，不要别的文字：
{{"units": [{{"n": 1, "category": "从清单里选一个", "intents": ["短词"]}}]}}

镜头列表：
{units}

注意：
- category 必须原样用清单里的分类名，不要自己造，也不要用"其他"
- **分类看"这段在做什么、给观众看什么"，不看在哪儿拍**：户外场地做普拉提、拉伸、
  展示身材、跟练，不要选「户外运动」；只有真正在跑步 / 跳操 / 广场舞 / 户外锻炼过程，才选「户外运动」
- 先按分类说明判断画面里是谁、几个人、什么场景，再选分类：
  · 画面里是**两个人一起做动作**（一个人在带另一个练、师生同练、双人同步练习）时，
    优先选「带学员 / 带练 / 大场景带练」这类双人分类
  · 明确是两个学员/素人自己练，才选「素人体式」；只有一个老师出镜选老师单人类（体式类）
  · 单人对着手机 / 支架 / 客厅跟练，选「对着手机练习」
- 文案在讲身材变化 / 变好看了 / 紧致了 / 效果 → 「利益点」优先
- 文案在讲跟着我练 / 每天几分钟 / 手机跟练 → 跟练类（对着手机练习 / 素人体式）
- 文案在讲动作教学 / 体式 / 动作简单轻柔 → 体式类（老师单人 / 素人体式），
  不要因为场地在户外就选「户外运动」
- intents 要贴这段画面，不要照抄文案
- n 必须是列表里真实存在的编号
"""


def label_units(key: str, units: list[tuple[str, str]], project: Project, *,
                model: str = MODEL, attempts: int = 4) -> list[dict]:
    """给每个（文案, 画面描述）回一条 {category, intents}。条数一定跟输入对齐。"""
    prompt = (PROMPT.replace("{menu}", category_menu(project))
              .replace("{units}", _unit_list(units)))
    # 这里有**意不关**深度思考（2026-11-19 实测）：关掉后 B 片 8 段里有 2 段
    # 从「老师单人体式」变成「对着手机练习」，分类决定配镜素材池，选材会变；
    # 开着思考能 8/8 复现原结果。这条链路宁可慢，不能动选材。
    data = ask_json([], prompt, check=_looks_like_units, key=key, model=model,
                    max_tokens=MAX_TOKENS, attempts=attempts)
    got = {int(item.get("n", 0)): item for item in (data or {}).get("units") or []}
    return [_clean(got.get(index + 1), project) for index in range(len(units))]


def category_menu(project: Project) -> str:
    """分类清单（名字 + 用户写的画面细节说明），给模型当判定依据。"""
    lines = [f"- {item.name}：{item.note or '（这个分类还没写说明）'}"
             for item in project.categories]
    return "\n".join(lines) or "- （这个项目还没有分类）"


def category_signature(project: Project) -> str:
    """分类清单的指纹：分类名或说明一改，老打标结果就作废。"""
    return "|".join(f"{item.name}:{item.note}" for item in project.categories)


def _unit_list(units: list[tuple[str, str]]) -> str:
    return "\n".join(
        f"{index + 1}. 当时在说：{text or '（没读到字幕）'} ｜ 画面：{scene or '（没描述）'}"
        for index, (text, scene) in enumerate(units))


def _looks_like_units(data: dict) -> bool:
    units = data.get("units")
    return isinstance(units, list) and bool(units) and all(
        isinstance(item, dict) and isinstance(item.get("n"), int) for item in units)


def _clean(item: dict | None, project: Project) -> dict:
    item = item or {}
    category = str(item.get("category") or item.get("strategy") or "").strip()
    intents = [str(word).strip()[:16] for word in (item.get("intents") or [])[:6]
               if str(word).strip()]
    return {"strategy": category if project.is_category(category) else "",
            "intents": intents}

