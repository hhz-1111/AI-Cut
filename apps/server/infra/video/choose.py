"""让模型挑素材：给一段口播文案 + 候选素材的文字画像，要一份按合适度排序的名单。

**为什么不用图**：26 条素材一次发几十张图，上一轮已经验过"图一多发就会张冠李戴"。
素材画像是**一次性**问出来的（见 infra/video/materials.py），之后每次配镜都是文字
对文字 —— 便宜又快（实测一条 7.7 秒，而且不花 image token）。

**为什么让模型回编号不回素材 id**：素材名是 32 位内容哈希，让它回哈希迟早回错；
回一个 1~26 的编号，错了也看得出来（越界的直接丢掉，不会把别段素材当成这段）。
"""

from ...domain.video.match import Pick
from ...domain.video.materials import MaterialProfile
from .vision import MODEL, ask_json

MAX_TOKENS = 1500

#: 提示词版本。**改 PROMPT 或候选格式就 +1** —— 配镜缓存靠它失效，
#: 不然模型换了个问法，缓存还拿着老答案。
#: 5→6（2026-11-22 3.4）：候选池默认改软边界，"不要跨大类挑"必须改成软约束。
PROMPT_VERSION = "6"

PROMPT = """下面是一段口播视频里"要换掉的那一段"正在说的话，以及这个项目素材库里能用的空镜素材。

这一段要说的话：
{script}

{teacher}

{examples}

候选素材（编号 | 分类 | 时长 | 画面在演什么 | 适合接什么话）：
{candidates}

{used}

请挑出**最适合拿来配这段话的画面**，按合适程度从高到低排，最多 {wanted} 个。

只回一个 JSON，不要别的文字：
{{"picks": [{{"n": 1, "why": "一句话理由"}}]}}

怎么挑（按这个顺序想）：
- **先看指导语怎么定类**：写了「文案意图 / 文案纠错 → X」就以 X 为目标大类；写「原片兜底」时
  原片大类只是兜底。目标大类只是**优先**，不是围墙 —— 候选是按画面描述排过序的，**分类命中
  只是加分项**：如果某条素材的「画面在演什么」和「这一段原片画面描述」明显更像，就跨大类挑它。
- **但别跨到明显无关的类**：讲肩颈酸痛、身材展示、跟练动作，就不要挑跑步、跳广场舞、跳操、
  户外运动这类「户外运动」画面；只有文案或原片画面本身在讲跑步/跳舞/户外时才允许。
- **同一目标大类里先看子分类**：候选行里写着「大类/子类」。如果这段话明显在说某个子类
  （比如腰腹、手臂、肩颈），优先挑同一子类；说不上来就按画面贴不贴。
- 再参考指导语里的「这一段文案在说什么」和「这一段原片画面描述」：同类动作/场景优先。
- 候选里实在没有贴的，就按这段话本身在讲什么挑，别为了像原片硬凑不相干的画面。
- 讲肩颈酸痛就配颈肩不适的画面；讲跟着练动作就配人在做动作的画面。
- 文案里出现「学员/助教」「在家对着手机练」「自己跟练」这类，**优先「对着手机练习」大类**；
  出现「老师/教练带学员、教学演示」优先「老师带学员练习」；**不要因为候选里素人素材多就换成
  「素人体式」**——素人素材只是备选，不是默认。
- 讲身材、体态、减脂这类抽象的话，配"具体在运动或展示身材"的画面，别配纯风景凑数。
- n 必须是候选列表里真实存在的编号。
- why 说清"画面哪一点对上了原片大类/子类/文案"。
"""

#: 从标准答案库里取几条当例子。取太多会把提示词撑长、还会分散注意力
EXAMPLE_COUNT = 4


def mimo_chooser(key: str = "", model: str = MODEL, pairs: list[dict] | None = None):
    """真的问多模态模型（这次是纯文字）。返回排好序的 Pick。

    pairs 是**标准答案库**（`workspace/broll_pairs.json`：源片里"这段话配这个画面"）。
    有它的时候，每次配镜都会先取出最像的几条当例子 —— 模型是照着规范学，不是凭空猜。
    """

    def choose(script_text: str, candidates: list[MaterialProfile], wanted: int,
               used: dict[str, int] | None = None, hint: str = "") -> list[Pick]:
        examples = examples_note(similar_pairs(script_text, pairs or []))
        data = ask_json([], prompt_for(script_text, candidates, wanted, used or {}, hint,
                                       examples),
                        check=picks_ok(len(candidates)), key=key, model=model,
                        max_tokens=MAX_TOKENS, thinking="disabled")
        return picks_of(data, candidates)

    return choose


def _bigrams(text: str) -> set[str]:
    clean = "".join(ch for ch in text if ch.strip())
    return {clean[index:index + 2] for index in range(len(clean) - 1)} or {clean}


def similar_pairs(text: str, pairs: list[dict], count: int = EXAMPLE_COUNT) -> list[dict]:
    """从标准答案库里挑最像的几条（按字的重合度，本地算，不花钱）。

    为什么"字的重合"就够用：这些话都很短、话题词很集中（手机/酸痛/体态/腹部…），
    字面重合度已经能把同类挑出来。**以后库大了换成向量检索也只动这一个函数。**
    """
    want = _bigrams(text)
    if not want or not text.strip():
        return []

    scored = []
    for item in pairs:
        got = _bigrams(str(item.get("text", "")))
        scored.append((len(want & got) / len(want | got), item))
    scored.sort(key=lambda row: -row[0])
    return [item for score, item in scored[:count] if score > 0]


def examples_note(examples: list[dict]) -> str:
    """把"规范里类似的话配的是什么画面"写成提示词里的一段。

    这一段是**从源片扒出来的标准答案**，不是我们编的规则：源片的后贴口播本来就是
    按规范配好空镜的，照着它学比硬编码几条关键词靠谱，素材库大了也一样能用。
    """
    if not examples:
        return ""
    lines = [f"· 「{str(item.get('text', ''))[:40]}」→ {str(item.get('scene', ''))[:44]}"
             for item in examples if item.get("scene")]
    if not lines:
        return ""
    return ("**规范里类似的话是这么配的**（从源片扒出来的标准答案）：\n"
            + "\n".join(lines)
            + "\n请按同样的思路挑**同类**画面。")


def used_note(candidates: list[MaterialProfile], used: dict[str, int]) -> str:
    """哪些素材这条片子已经用过了。重复上片观众一眼看得出来，所以要说清。"""
    numbers = [str(index + 1) for index, item in enumerate(candidates)
               if used.get(item.asset_id)]
    if not numbers:
        return "这条片子里到目前为止还没用过任何素材。"

    return (f"注意：这条片子里已经用过这些素材了：{'、'.join(numbers)}。"
            f"**同一段素材在这条片子里只用一次** —— 请从候选里另挑一条**也搭得上**的。\n"
            f"两边都要顾：为了避开重复去挑一条跟文案对不上的，不行；"
            f"一条都搭不上时才允许重复（那时会从素材的另一段开播）。")


def prompt_for(script_text: str, candidates: list[MaterialProfile], wanted: int,
               used: dict[str, int] | None = None, hint: str = "",
               examples: str = "") -> str:
    lines = [f"{index + 1}. [{item.group}] {item.duration_sec:.1f}秒"
             f" | 思路：{item.strategy or '没标'}"
             f" | {item.summary}"
             f" | 适合接：{'、'.join(item.intents) or '没标'}"
             for index, item in enumerate(candidates)]
    return PROMPT.format(script=script_text, candidates="\n".join(lines), wanted=wanted,
                         teacher=hint, examples=examples,
                         used=used_note(candidates, used or {}))


def picks_ok(count: int):
    """ask_json 的 check：picks 得是一串编号在范围内、带理由的对象。

    把这个保证放在 check 里，下面就能直接取值 —— 也顺便让"模型回了一串废编号"
    这种情况走重试，而不是把废编号当成挑好了。
    """

    def check(data: dict) -> bool:
        picks = data.get("picks")
        if not isinstance(picks, list) or not picks:
            return False
        return all(isinstance(item, dict) and isinstance(item.get("n"), int)
                   and 1 <= item["n"] <= count for item in picks)

    return check


def picks_of(data, candidates: list[MaterialProfile]) -> list[Pick]:
    """把编号换成素材 id。同一段素材只留第一次出现的位置。"""
    found: list[Pick] = []
    seen: set[str] = set()

    for item in (data or {}).get("picks") or []:
        asset_id = candidates[item["n"] - 1].asset_id
        if asset_id in seen:
            continue
        seen.add(asset_id)
        found.append(Pick(asset_id=asset_id, why=str(item.get("why", "")).strip()[:120]))
    return found
