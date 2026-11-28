"""让多模态模型判断一个镜头里主播在"做什么"。

问的是**主播在做什么**，不是"画面里有没有主播" —— 用户指出过：
空镜里**也可能有主播在做动作**（教学演示），那时候认人会把它误判成口播。

**v5（2026-11-14 用户定）**：模型不只回一个类别，还要回一组**结构化证据**
（有没有人、正不正对镜头、嘴动没动、身体动没动、是不是演示场景、有没有水印）。
换不换由 domain 的规则从证据合成，不再让"走动/户外/剧情/宣传片"一句话一票否决 ——
旧提示词把"边走边说、自拍边走边说"判成要换，跟用户要求相反；还把画面角标的
"视频内容为剧情演绎"当成了判据，误盖过 3.64 秒口播 CTA。
另外：画面里的字幕/水印/角标**一律忽略**，只按画面内容判断。

为什么这个文件在 infra：调的是外部大模型服务，会换供应商、会改 API、
要配 key。domain 只认"给我一个镜头的判断"这个约定（AGENTS.md §3.2）。

抽帧和发请求的活在 vision.py —— 检测、素材画像、读口播文案是同一套东西。
"""

import time
from dataclasses import replace

from ...domain.video import KIND_ACTION, KIND_OTHER, KIND_TALKING, Shot
from ...domain.video.brolls import ShotVerdict, evidence_of
from ...domain.video.detector import KEEP_ON_FAILURE_SCENE
from .vision import MODEL, VisionUnavailable, ask_json, classify_width, extract_frame

#: 一个镜头抽几帧给模型看。5 帧覆盖前中后：判断"嘴在动/人在走"这种连续动作，
#: 3 帧容易正好落在闭嘴/停顿的一瞬。位置避开首尾转场（转场帧会把模型带偏）。
FRAME_POSITIONS = (0.15, 0.3, 0.5, 0.7, 0.85)
#: 第一次没判稳时换一组更靠中间的帧再问一次；只多花一次调用，别直接放弃。
RETRY_POSITIONS = (0.25, 0.4, 0.5, 0.6, 0.75)
#: 5 帧两次都没答上来时退回 3 帧再试一次。实测模型偶发空回（同一镜头
#: 有时两次都失败、隔几分钟又答得出来），3 帧请求更小，成功率高一些。
FALLBACK_POSITIONS = (0.1, 0.5, 0.9)
#: 最后的兜底：3 帧 + 缩到 640 宽。请求体积小一半，专治偶发空回/超时；
#: 只用来救"明确在做动作"的镜头，弱证据不算数。
WEAK_POSITIONS = (0.2, 0.5, 0.8)
# 判镜头时抽帧缩到多宽：跟着当前 provider 预设走（qwen=360、mimo=原尺寸），
# MIMO_CLASSIFY_WIDTH 可覆盖；缩了必须重验准确率再上线。0 = 原尺寸。
WEAK_WIDTH = 640

#: 提示词版本。改 PROMPT / 抽帧位置 / 重试或二次确认规则就 +1 —— 检测缓存和分镜计划缓存靠它失效。
#: 2026-11-19 关深度思考 + 收敛二次确认没改提示词和判定口径（实测 24 个镜头 kind 与旧缓存
#: 24/24 一致），所以那次**故意不 +1**：旧缓存仍然有效，别让一次提速把用户已经分析过的片子
#: 全部作废、逼着重新花几分钟和一份模型钱。
#: 2026-11-22 +1（8→9）：新增 talk_to_camera / full_body 两个证据字段，裁决从"嘴动一票"
#: 改成"口播保护 + 演示可换"；旧回答缺这两个字段，绝不能再拿来套新规则。
#: 2026-11-22 +1（9→10）：口播/展示边界。d42 尾段"对镜整理仪容/展示气质"被填成
#: talk_to_camera=true 直接保留，漏了用户要换的利益点空镜；现在对镜/穿搭/身材/前后对比
#: 这类"给人看"的画面一律 demo_scene=true、talk_to_camera=false。
PROMPT_VERSION = "10"


PROMPT = """这是同一个视频里某个镜头的 5 张画面（按时间先后）。

只回一个 JSON，不要别的文字，也不要写注释：

{"kind": "讲话" | "做动作" | "其他",
 "scene": "一句话描述画面在干什么",
 "reason": "一句话理由",
 "evidence": {"person": true, "facing_camera": true, "mouth_moving": true,
              "body_moving": false, "demo_scene": false,
              "talk_to_camera": true, "full_body": false, "watermark": false}}

evidence 每个字段什么意思（都填 true/false）：

- person：画面里有没有主要人物
- facing_camera：人物是不是正面朝镜头、脸看得见（自拍、走动中自拍也算）
- mouth_moving：这 5 张里嘴有没有明显张合、像在说话
- body_moving：身体/四肢有没有大幅运动，或者人在走动
- demo_scene：画面重点是演示动作/**展示身材、气质、穿搭、前后对比**、展示怎么用，
  而不是对镜头讲知识。**对镜整理仪容/照镜子摆姿势给人看，也算 true**。
- talk_to_camera：正脸、近景/半身，对着镜头**讲知识/教学/介绍课程**，说话是画面的主要内容。
  **全身展示、演示动作、走动走位、对镜整理仪容、展示气质/身材/穿搭/前后对比的时候，
  哪怕嘴在动也填 false**（这类是"给人看"，不是"听你讲"）。
- full_body：能看到完整身体（头顶到脚/腿），或者腰腹、腿部大面积可见（全/中全景）。
  近景、半身、特写填 false。
- watermark：画面里有没有角标、水印、片头字

三类怎么分：

- **讲话** = 一个人**正对着镜头讲解/介绍/引导观众**，说话是画面的主要内容。
  **边走边说、拿手机自拍边走边说，只要主要是在讲，都算讲话**（talk_to_camera=true）。
- **做动作** = 画面的重点是**演示动作/展示身材/展示怎么用**（健身、拉伸、跟练、
  展示腰腹），哪怕他嘴上也在说话（demo_scene，或者 full_body + body_moving）。
- **其他** = 没有主要人物的画面：纯素材、产品特写、文字卡、多人场景、动画。

正反例（照这个口径填 evidence）：

- 近景/半身、正对镜头讲解 → 讲话：talk_to_camera=true、full_body=false、demo_scene=false。
- 对镜整理仪容/整理头发妆容、展示"整个人气质"（哪怕嘴在动）→ 做动作：
  talk_to_camera=false、demo_scene=true（这是效果展示，不是讲课）。
- 在镜头前展示穿搭、身材、前后对比（哪怕嘴在动）→ 做动作：
  talk_to_camera=false、demo_scene=true。
- 老师正脸近景讲知识/讲课程价格（没有展示身材/穿搭的目的）→ 讲话：
  talk_to_camera=true、demo_scene=false。
- 全身展示身材、嘴上还在讲解 → 做动作：talk_to_camera=false、full_body=true、
  body_moving=true、demo_scene=true。
- 演示拉伸/跟练动作、嘴在动 → 做动作：talk_to_camera=false、demo_scene=true。
- 全身站定、正对镜头讲课（没有演示/展示目的）→ 讲话：talk_to_camera=true、
  full_body=true、demo_scene=false。
- 手部/脚部特写示范动作 → 做动作：talk_to_camera=false、full_body=false、demo_scene=true。
- 走路背影/户外走位展示身材 → 做动作：talk_to_camera=false、full_body=true、
  body_moving=true。

⚠️ 只按**画面内容**判断。画面里的字幕、水印、角标、片头字
（比如"剧情演绎""宣传片""广告"）**一律忽略**，不要因为出现这些字就改判。
⚠️ 拿不准时问自己：**"观众看这段是为了听他讲，还是为了看动作/展示？"**
   听讲 → 讲话；看动作/展示 → 做动作。
   再问一句：**"这段是给人看身材/气质/穿搭/仪容的吗？"** 是 → talk_to_camera 先填 false
   （哪怕嘴在动，那是在边展示边说）；只讲知识、没有展示目的 → talk_to_camera 填 true。
"""

#: 只在证据互相矛盾时问（比如"又在演示、嘴又在动"）：到底是讲还是在演示。
#: 旧版是"初判讲话就无条件再问一次"，正是它把对镜头讲话的 CTA 翻成了做动作。
CONFIRM_PROMPT = """这是同一个视频里某个镜头的 5 张画面。只判断一件事：

画面里的人是不是**正在对镜头讲话**（正脸、近景/半身，讲知识/教学/介绍课程），
而不是在演示动作、展示身材/气质/穿搭/前后对比或展示使用场景？

对镜整理仪容、展示气质/身材/穿搭/前后对比 → talking 填 false；全身展示、演示动作、
走动走位 → talking 填 false。纯讲知识、没有展示目的才填 true。走动、户外、室内、
有没有角标水印、像不像宣传片，都**不影响**这个判断。
只回 JSON：{"talking": true/false, "reason": "一句话"}"""


class MiMoShotClassifier:
    """调小米 MiMo 的多模态接口判镜头。

    key 只从环境变量读（`MIMO_API_KEY`），绝不写进文件、绝不打进日志。
    """

    def __init__(self, model: str = MODEL, api_key: str | None = None,
                 sleep_sec: float = 0.0) -> None:
        self.model = model
        self._key = api_key or ""
        # 检测已经改成多个镜头并发问了，不用再人为歇；留着这个参数是给单线程脚本用。
        self.sleep_sec = sleep_sec

    def __call__(self, video: str, shot: Shot, fps) -> ShotVerdict:
        """返回结构化判断。判不出来时**按保留处理**，宁可不换。

        换不换由 domain 的 _decide 从证据合成（2026-11-22 D2：talk_to_camera 保护
        口播，demo_scene / 全身+身体在动 才可换）。这里只决定要不要多问一次：
        只有"判了讲话、但证据不干净"的镜头才问第二意见 —— 模型偶尔把**演示动作**
        说成讲话（实测同一镜头第一次讲话、第二次做动作），证据里留着身体动作/
        演示场景的就该再问一句。证据齐全、每一项都指向"正脸近景对镜讲"的明确
        讲话不再问第二次 —— 2026-11-19 用户问过"有必要重复那么多次吗"，
        对这类镜头第二意见只会白花钱白等时间（关思考后每镜头快 1.7 倍，
        再省掉这一次多余调用；两条新片 24 镜头实测调用 41→33，类别不变）。
        有人的镜头里"又在演示、嘴又在动"不再走 _confirm：结构化证据里 demo_scene=True
        时，domain 的 _decide 本来就判"换"，再让模型用一句话二次裁决只会随机翻回讲话
        （2026-11-19 验收复现 B 片 304–401 被翻成讲话、少覆盖 97 帧）。只有"没有主要人物
        但对镜头有嘴动/正脸"这种真矛盾才问；没判稳的镜头由 detector 的 _retry_unsteady
        串行补问一次，不在这里重复。
        """
        verdict = self._judge(video, shot, fps)
        if verdict is None:
            return ShotVerdict(kind=KIND_TALKING, scene=KEEP_ON_FAILURE_SCENE)
        if _needs_second_opinion(verdict):
            second = self._judge(video, shot, fps, positions=RETRY_POSITIONS,
                                 strict=False, confirm=False)
            if second is not None and _action_evidence(second):
                verdict = second
        time.sleep(self.sleep_sec)
        return verdict

    def _judge(self, video: str, shot: Shot, fps,
               positions=FRAME_POSITIONS, strict: bool = True,
               confirm: bool = True) -> ShotVerdict | None:
        """问一次；首次失败换帧重问；证据矛盾再问确认。返回 None = 没判稳。"""
        data = self._ask(video, shot, fps, positions, strict)
        if data is None and positions is FRAME_POSITIONS:
            data = self._ask(video, shot, fps, RETRY_POSITIONS, strict=False)
        if data is None and positions is FRAME_POSITIONS:
            data = self._ask(video, shot, fps, FALLBACK_POSITIONS, strict=False)
        if data is None and positions is FRAME_POSITIONS:
            width = classify_width()
            weak_width = min(WEAK_WIDTH, width) if width else WEAK_WIDTH
            data = self._ask(video, shot, fps, WEAK_POSITIONS, strict=False,
                             width=weak_width)
            if data is None:
                return None
            # 缩图兜底只认"明确在做动作/演示"，弱证据按没判稳处理
            return _verdict_of(data) if _action_evidence(_verdict_of(data)) else None
        if data is None:
            return None
        verdict = _verdict_of(data)
        if confirm and _contradictory(verdict.evidence):
            ruling = self._confirm(video, shot, fps)
            if ruling is None:
                return None
            verdict = _arbitrated(verdict, ruling)
        return verdict

    def _confirm(self, video: str, shot: Shot, fps) -> bool | None:
        """真矛盾（没人物却有正脸/嘴动）时再问一次；没答上来返回 None。

        这次调用保留深度思考：只回一个 JSON，但数量很少（2026-11-19 实测它关思考
        更容易把"演示"翻成"讲话"，正是少覆盖空镜的来源），不省这点时间。
        """
        data = ask_json(self._frames(video, shot, fps, RETRY_POSITIONS),
                        CONFIRM_PROMPT, check=_talking_ok, key=self._key,
                        model=self.model, max_tokens=200)
        if isinstance(data, dict) and isinstance(data.get("talking"), bool):
            return bool(data["talking"])
        return None

    def _ask(self, video: str, shot: Shot, fps, positions,
             strict: bool, width: int | None = None) -> dict | None:
        check = _verdict_ok if strict else _kind_ok
        return ask_json(self._frames(video, shot, fps, positions, width),
                        PROMPT, check=check, key=self._key, model=self.model,
                        attempts=3, max_tokens=500, thinking="disabled")

    def _frames(self, video: str, shot: Shot, fps,
                positions=FRAME_POSITIONS, width: int | None = None) -> list[bytes]:
        span = shot.end_frame - shot.start_frame
        actual_width = classify_width() if width is None else width
        # 宽度跟着 provider 预设走（qwen 缩到 360 压成本；mimo 原尺寸，准确率是按原尺寸验过的）。
        # 传 fps 是为了走快速 seek（200~400ms 一帧 → 70~110ms，像素一致）。
        return [extract_frame(video, shot.start_frame + int(span * ratio),
                              width=actual_width, fps=fps)
                for ratio in positions]


def _verdict_of(data: dict) -> ShotVerdict:
    """模型回答 → ShotVerdict。证据缺字段就留空，裁决那边按没判稳 → 保留。"""
    return ShotVerdict(
        kind=str(data.get("kind", "")),
        scene=str(data.get("scene", ""))[:120],
        reason=str(data.get("reason", ""))[:160],
        evidence=evidence_of(data.get("evidence")) or {},
    )


def _action_evidence(verdict: ShotVerdict) -> bool:
    """第二意见是不是"明确在做动作/演示"：要演示场景，或"全身 + 身体在动"。"""
    if verdict.kind != KIND_ACTION:
        return False
    evidence = verdict.evidence or {}
    return bool(evidence.get("demo_scene")
                or (evidence.get("full_body") and evidence.get("body_moving")))


def _clear_talking(evidence: dict) -> bool:
    """证据是不是"清清爽爽的对镜头讲话"：人、正脸、talk_to_camera 全 true，且不是演示。"""
    return (bool(evidence.get("person")) and bool(evidence.get("facing_camera"))
            and bool(evidence.get("talk_to_camera"))
            and not evidence.get("demo_scene"))


def _needs_second_opinion(verdict: ShotVerdict) -> bool:
    """只有"判了讲话、但证据不干净"的镜头才值得再问一次第二意见。

    明确讲话（_clear_talking：正脸近景、talk_to_camera=true、不是演示）不再问；
    证据缺字段（空 evidence）或里面留着演示场景/全身展示这类跟"讲话"打架的
    信号时，才让模型换个帧再看一眼。
    """
    return verdict.kind == KIND_TALKING and not _clear_talking(verdict.evidence or {})


def _contradictory(evidence: dict) -> bool:
    """只有"没人物、却有正脸/嘴动/对镜讲"这种真矛盾才值得再问一次。

    有人的镜头里 demo_scene=True + mouth_moving=True 不算矛盾：domain 的 _decide
    明确"演示场景优先于嘴动"，再问确认会把演示随机翻回讲话、少覆盖空镜。
    2026-11-19 验收在 B 片复现过：304–401 演示镜头被确认翻成讲话，少 97 帧。
    """
    if not evidence:
        return False
    if evidence.get("person"):
        return False
    return bool(evidence.get("facing_camera") or evidence.get("mouth_moving")
                or evidence.get("talk_to_camera"))


def _arbitrated(verdict: ShotVerdict, talking: bool) -> ShotVerdict:
    """矛盾时按二次回答裁决：对镜头讲 → 不算演示；否则按演示处理。"""
    if talking:
        return replace(verdict, kind=KIND_TALKING,
                       evidence={**verdict.evidence, "person": True,
                                 "facing_camera": True, "talk_to_camera": True,
                                 "demo_scene": False},
                       reason=_with_note(verdict.reason, "二次确认：对镜头讲话"))
    return replace(verdict, kind=KIND_ACTION,
                   evidence={**verdict.evidence, "demo_scene": True,
                             "talk_to_camera": False},
                   reason=_with_note(verdict.reason, "二次确认：演示/展示为主"))


def _with_note(reason: str, note: str) -> str:
    return f"{reason}；{note}" if reason else note


def _kind_ok(data: dict) -> bool:
    return str(data.get("kind", "")) in (KIND_TALKING, KIND_ACTION, KIND_OTHER)


def _verdict_ok(data: dict) -> bool:
    """第一次提问要求"类别 + 完整证据"都齐；不齐就换中间帧重问一次。"""
    return _kind_ok(data) and evidence_of(data.get("evidence")) is not None


def _talking_ok(data: dict) -> bool:
    return isinstance(data.get("talking"), bool)
