"""工程的数据结构。

只放"工程是什么"，不管它存在哪 —— 存文件还是存数据库是 infra 的事。
时间轴本身仍然是唯一真相源，这里只多包一层工程该有的作业信息
（第几次编辑、什么时候动的、封面是哪一帧）。
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json

# 工程状态。done = 已经出过片
STATUS_DRAFT = "draft"
STATUS_RENDERING = "rendering"
STATUS_DONE = "done"
STATUS_FAILED = "failed"

TITLE_MAX_CHARS = 60

# 工程类型。智能换空镜和数字人成片是两套工程，首页各自只列自己那类。
KIND_REWORK = "rework"
KIND_DIGITAL_HUMAN = "digital_human"
KIND_CHOICES = (KIND_REWORK, KIND_DIGITAL_HUMAN)


def now_iso() -> str:
    """当前时间。统一 UTC，别用本地时区 —— 换台机器时间就对不上了。"""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def timeline_fingerprint(timeline: dict) -> str:
    """时间轴**内容**指纹：键顺序/空白不影响，内容一样就一样。

    用途：成片复用别只看版本号。用户重新分析、套用方案后版本会 +1，
    但只要时间轴内容没变，成片就可以直接用，不该重渲一遍（2026-11-06 用户反馈
    "不要老是重新出片"）。前后端都用后端算好的这个值比较，避免 JS/Python
    JSON 序列化口径不同导致永远不相等。
    """
    raw = json.dumps(timeline or {}, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class ProjectRecord:
    """一个工程。`timeline` 是编辑状态全量，原样存，不在这里拆。"""

    id: str
    title: str
    timeline: dict
    version: int = 1
    status: str = STATUS_DRAFT
    output: dict = field(default_factory=dict)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)
    # 空串 = 老工程没记类型；落盘时统一按 resolved_kind 写，读回来就定下来了
    kind: str = ""

    @property
    def resolved_kind(self) -> str:
        """显式 kind 优先；老工程没 kind 时看时间轴里有没有数字人回链。"""
        if self.kind:
            return self.kind
        meta = self.timeline.get("meta") or {}
        if isinstance(meta, dict) and str(meta.get("digital_task_id") or ""):
            return KIND_DIGITAL_HUMAN
        return KIND_REWORK

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "version": self.version,
            "status": self.status,
            "output": self.output,
            "timeline": self.timeline,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "kind": self.resolved_kind,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ProjectRecord":
        """工程文件可能只被手改了一半，这里给全默认值，别让读取直接崩。

        注意：project_id 在时间轴里也有一份，且必须和工程 id 一致 ——
        加载时会对齐（见 repository 的文件实现），两处不一致是数据坏了。
        """
        return cls(
            id=str(data["id"]),
            title=str(data.get("title") or "未命名工程"),
            timeline=dict(data.get("timeline") or {}),
            version=int(data.get("version", 1)),
            status=str(data.get("status", STATUS_DRAFT)),
            output=dict(data.get("output") or {}),
            created_at=str(data.get("created_at") or now_iso()),
            updated_at=str(data.get("updated_at") or now_iso()),
            kind=str(data.get("kind") or ""),
        )
