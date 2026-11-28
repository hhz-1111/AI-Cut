"""空镜素材的画像：画面属性（谁、几个人、什么场景、在做什么）。

分类由**用户上传时选的目录**决定，是唯一权威。AI 只负责把画面看细：
人数、身份关系、场景尺度、景别、动作、画面文字；不再自己给素材挑"思路"。
AI 如果觉得分类明显不符，只回一条 `suggested_category` 提示（前端问用户要不要改），
绝不自动改分类、也不参与配镜打分。

domain 只描述"画像长什么样"；怎么问出来的（抽帧、调多模态模型）在 infra。
"""

from dataclasses import dataclass

from ..timeline.timecode import parse_fps

#: 场景尺度/景别的取值。展示和匹配都用这套词，别到处造同义词。
SCENE_SCALES = ("特写", "近景", "中景", "全景", "大场景")

#: 场景类型。
SETTINGS = ("教室", "居家", "舞台", "户外", "其他")

#: 一条素材的身份关系。老师/素人的身份由分类决定，这里只描述画面里有什么人。
ROLES = ("老师本人", "老师+学员", "素人", "学员", "混合", "无人物")


@dataclass(frozen=True)
class MaterialProfile:
    """一条空镜素材：用户给的分类 + AI 看到的画面事实。"""

    asset_id: str
    filename: str = ""
    project: str = ""          # 项目（普拉提 / 瑜伽）——配镜只在同项目里挑
    group: str = ""            # 用户分类（唯一权威）
    summary: str = ""          # 一句话：这段画面在演什么
    tags: tuple[str, ...] = ()
    on_screen_text: str = ""   # 画面上的字（文字卡、价格牌之类）
    intents: tuple[str, ...] = ()   # 适合配什么话
    content_hash: str = ""
    frames: int = 0
    fps: str = "30"
    width: int = 0
    height: int = 0
    # —— 以下由 AI 补充，用来在同一分类里挑得更准 ——
    people: str = ""           # 人数："1人" / "2人" / "3~5人" / "多人"
    roles: str = ""            # 身份关系，取值见 ROLES
    scene_scale: str = ""      # 景别/空间尺度，取值见 SCENE_SCALES
    setting: str = ""          # 场景类型，取值见 SETTINGS
    action: str = ""           # 在做什么动作（一句话）
    shot_notes: str = ""       # 构图/机位等补充
    #: AI 怀疑更像哪个分类（只给用户提示，不参与配镜；空 = 没意见）
    suggested_category: str = ""
    conflict_reason: str = ""

    @property
    def strategy(self) -> str:
        """旧字段名的兼容读法：素材的"思路"就是它所在的用户分类。"""
        return self.group

    @property
    def duration_sec(self) -> float:
        fps = float(parse_fps(self.fps))
        return self.frames / fps if fps else 0.0

    def to_dict(self) -> dict:
        return {
            "asset_id": self.asset_id,
            "filename": self.filename,
            "project": self.project,
            "group": self.group,
            "summary": self.summary,
            "tags": list(self.tags),
            "on_screen_text": self.on_screen_text,
            "intents": list(self.intents),
            "content_hash": self.content_hash,
            "frames": self.frames,
            "fps": self.fps,
            "width": self.width,
            "height": self.height,
            "people": self.people,
            "roles": self.roles,
            "scene_scale": self.scene_scale,
            "setting": self.setting,
            "action": self.action,
            "shot_notes": self.shot_notes,
            "suggested_category": self.suggested_category,
            "conflict_reason": self.conflict_reason,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MaterialProfile":
        return cls(
            asset_id=str(data["asset_id"]),
            filename=str(data.get("filename", "")),
            project=str(data.get("project", "")),
            group=str(data.get("group", "")),
            summary=str(data.get("summary", "")),
            tags=tuple(str(tag) for tag in data.get("tags") or []),
            on_screen_text=str(data.get("on_screen_text", "")),
            intents=tuple(str(tag) for tag in data.get("intents") or []),
            content_hash=str(data.get("content_hash", "")),
            frames=int(data.get("frames", 0)),
            fps=str(data.get("fps", "30")),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
            people=str(data.get("people", "")),
            roles=str(data.get("roles", "")),
            scene_scale=str(data.get("scene_scale", "")),
            setting=str(data.get("setting", "")),
            action=str(data.get("action", "")),
            shot_notes=str(data.get("shot_notes", "")),
            suggested_category=str(data.get("suggested_category", "")),
            conflict_reason=str(data.get("conflict_reason", "")),
        )
