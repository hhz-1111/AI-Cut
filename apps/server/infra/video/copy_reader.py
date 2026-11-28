"""问模型：每段口播在说谁、说什么、更该配哪类画面。

只发文字、不发图（画面描述检测阶段已经有了），一条片子一次调用 —— 便宜、快。
**模型回答不可靠时不能让配镜失败**：这里只负责"问到了就返回、问不到就返回 None"，
兜底的关键词规则在 domain/video/copy_reading.py，两边词表一致。
"""

from pathlib import Path

from ...domain.video.copy_reading import RULE_VERSION, CopyWindow
from . import cache
from .scene_labeler import category_signature
from .vision import MODEL, ask_json

CACHE_NAME = "copy_readings.json"
#: 改 PROMPT 或返回字段就 +1 —— 模型理解变了，老结果不能再用。
PROMPT_VERSION = "3"
#: 规则版本也进缓存 key：规则改了，哪些段该问模型可能变了。
#: 3-：key 里开始带"项目 + 分类清单"，同一份素材在不同项目下不吃错缓存（2026-11-06）
CACHE_VERSION = f"3-{PROMPT_VERSION}-r{RULE_VERSION}"
#: 一次只问 5 段。13 段一起发，模型把额度全花在思考上、正文是空的（实测 80 秒白等）。
CHUNK_SIZE = 5
MAX_TOKENS = 2000

PROMPT = """下面是一条口播视频里若干段"要换成空镜"的地方。
每段给了：这一段正在说的话、它前后各一句（理解上下文用）、原片这里配的是什么画面/分类。
项目：{project}（老师：{teachers}）
这个项目的空镜分类（推荐分类只能用下面这些原样名字，不要自己造）：
{menu}

{units}

请判断**每一段**：这段话在说谁、在说什么、更该配哪类画面。只回一个 JSON：
{{"units": [{{"n": 1, "subject": "老师本人|学员/助教|用户|课程/价格|不明确",
  "intent": "老师资历|动作汇总|动作教学|效果展示|痛点缓解|跟练方式|价格课程|对比|学员见证|其他",
  "categories": ["分类名，按优先级从高到低，1~3 个"],
  "reason": "一句话说清为什么这么判断"}}]}}

判断规则（按优先级）：
1. **先看原片这里配了什么分类**：能沿用原片分类，就把对应分类排在前面（剪辑师的习惯要学）。
2. **但要看前后文判断这段话在说谁**，文案意思和原片画面冲突时**以文案为准**：
   - 说「你 / 你们 / 大家 / 姐妹们」→ subject=用户；「空腹的时候去、在家练、每天几分钟」
     这类指代用户的场景 → 配素人体式 / 对着手机练习，不要配老师。
   - 说「我 / 我们 / 从事 / 行业 / 十多年 / 经验 / 老师」→ subject=老师本人；
     **只能推荐老师本人的分类，绝对不能推荐助教、学员、素人**。
3. 段落在**列举多个动作/体式/干货**（"很多动作""这些体式""总结""分享给大家""几套"）
   → intent=动作汇总，**多宫格空镜排第一**（九宫格展示一堆体式），老师单人体式排后面。
4. 讲身材/体态变化（瘦、紧致、凹凸、挺拔）→ intent=效果展示，推荐利益点类（身材/状态/走路体态的展示）。
5. 讲酸痛/久坐/肩颈腰不舒服/肚子赘肉/大象腿/体态不好/太胖 → intent=痛点缓解，推荐痛点类。
6. 讲每天几分钟、在家、跟着我练、不用跑不用跳 → intent=跟练方式，推荐居家手机跟练/素人体式。
7. 讲价格/优惠/报价 → intent=价格课程，但 categories 仍按原片大类排，不要推「利益点」，价格/优惠不改变原片分类；报名/课程/领取只是行动号召，不要当报价；拿跑步/跳操/广场舞做对比（哪怕说的是"不用跑多少公里""跳多久的操"）→ intent=对比、推荐户外运动分类；用学员反馈证明效果 → intent=学员见证。
8. 分类名必须是上面清单里真实存在的；拿不准就给空数组，别瞎凑。
9. n 必须是分段列表里真实存在的编号。

注意：不要只抓这一段里的那句话，"你"可能出现在上一句（比如上一句说"你空腹的时候去"，
这一段是"练习美体普拉提"），要把前后一句连起来理解。
"""


def read_windows(key: str, asset_key: str, windows: list[CopyWindow], project,
                 cache_path, needed: list[bool] | None = None) -> list[dict | None]:
    """读一条片子的文案理解。缓存命中返回老结果；没有就调模型。

    needed 是"规则拿不准、确实要问模型"的段；其余段直接返回 None（调用方走规则）。
    这样常态下一条片子 0~1 次模型调用 —— 快、稳、省钱；问不到也不会让配镜失败。
    返回长度和 windows 一致的列表；某项问不出来就是 None。
    """
    want = list(needed) if needed is not None else [True] * len(windows)
    if len(want) != len(windows):
        want = [True] * len(windows)
    entry = _entry_key(asset_key, project)
    rows = _cached_rows(cache_path, entry, len(windows))
    missing = [index for index, need in enumerate(want) if need and rows[index] is None]
    for start in range(0, len(missing), CHUNK_SIZE):
        chunk = missing[start:start + CHUNK_SIZE]
        data = ask_json([], prompt_for([windows[index] for index in chunk], project),
                        check=_looks_like_units, key=key, model=MODEL,
                        max_tokens=MAX_TOKENS, attempts=2, thinking="disabled")
        if data is None:
            continue
        got = {int(item.get("n", 0)): item for item in data.get("units") or []}
        for offset, index in enumerate(chunk):
            rows[index] = got.get(offset + 1)
        _remember(cache_path, entry, rows)
    return rows


def _entry_key(asset_key: str, project) -> str:
    """同一份素材在不同项目/不同分类说明下问出来的理解不一样，缓存按项目分开。

    分类清单指纹跟着走：用户改了分类说明，AI 的推荐分类标准就变了，不能复用旧答案。
    """
    project_id = getattr(project, "id", "") or ""
    return f"{asset_key}|{project_id}|{category_signature(project) if project else ''}"


def _cached_rows(cache_path, asset_key: str, count: int) -> list[dict | None]:
    cached = cache.load(cache_path, CACHE_VERSION, lambda item: item).get(asset_key)
    if isinstance(cached, list) and len(cached) == count:
        return list(cached)
    return [None] * count


def prompt_for(windows: list[CopyWindow], project) -> str:
    teachers = "、".join(project.teacher_names) if project else "不限"
    return PROMPT.format(
        project=project.id if project else "未知",
        teachers=teachers,
        menu=_category_menu(project),
        units=_unit_list(windows))


def _category_menu(project) -> str:
    if project is None:
        return "（没有分类信息）"
    rows = [f"- {category.name}：{category.note or '（没有说明）'}"
            for category in project.categories]
    return "\n".join(rows)


def _unit_list(windows: list[CopyWindow]) -> str:
    lines = []
    for index, window in enumerate(windows):
        lines.append(
            f"{index + 1}. 这一段在说：{window.text or '（没读到字幕）'}\n"
            f"   上一句：{window.before or '（无）'} ｜ 下一句：{window.after or '（无）'}\n"
            f"   原片这里配的画面：{window.scene or '（没描述）'}"
            f"（分类：{window.strategy or '没标'}）")
    return "\n".join(lines)


def _looks_like_units(data: dict) -> bool:
    units = data.get("units")
    return isinstance(units, list) and bool(units) and all(
        isinstance(item, dict) and isinstance(item.get("n"), int) for item in units)


def _remember(cache_path, asset_key: str, rows: list) -> None:
    """一条一存：整条片子可能要跑几分钟，中间断了别把问过的全丢掉（那都是花了钱的）。"""
    existing = cache.load(cache_path, CACHE_VERSION, lambda item: item)
    existing[asset_key] = rows
    cache.save(cache_path, CACHE_VERSION, existing)


def cache_path_of(workspace: Path) -> Path:
    return Path(workspace) / CACHE_NAME


