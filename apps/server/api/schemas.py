"""接口的入参出参。

这一层只做两件事：**校验参数**、**把领域的对象翻成 JSON**。
业务判断一律不在这里（AGENTS.md §2.4：api 只做校验和转发）。

出参单独写一套模型，不直接把领域对象丢出去 —— 领域对象以后加个内部字段，
不该悄悄出现在接口响应里。
"""

from typing import Literal

from pydantic import BaseModel, Field

from ..domain.project import ProjectRecord
from ..domain.project.models import timeline_fingerprint
from .schemas_export import ExportResult

TITLE_MAX_CHARS = 60

# 接口版本。app 建实例和 health 检查都要用，放这里避免互相 import
API_VERSION = "0.1.10"
API_TITLE = "Cut 后端"


class CreateProjectRequest(BaseModel):
    title: str = Field(default="未命名工程", max_length=TITLE_MAX_CHARS)
    timeline: dict = Field(default_factory=dict)
    # 数字人成片工程只在数字人「成片工程」里出现，不混进智能换空镜首页
    kind: Literal["rework", "digital_human"] = "rework"


class RenameProjectRequest(BaseModel):
    """改工程标题。标题只是展示名，不参与时间轴和出片。"""

    title: str = Field(min_length=1, max_length=TITLE_MAX_CHARS)


class SaveTimelineRequest(BaseModel):
    """整体替换时间轴。version 是乐观锁，对不上服务端就报冲突。"""

    version: int = Field(ge=1)
    timeline: dict


class ProjectSummary(BaseModel):
    """列表页用的。不带 timeline —— 列表里塞全量时间轴，包会大得没法看。"""

    id: str
    title: str
    version: int
    status: str
    output: dict = Field(default_factory=dict)
    created_at: str
    updated_at: str
    kind: str = "rework"

    @classmethod
    def of(cls, record: ProjectRecord) -> "ProjectSummary":
        return cls(
            id=record.id,
            title=record.title,
            version=record.version,
            status=record.status,
            output=record.output,
            created_at=record.created_at,
            updated_at=record.updated_at,
            kind=record.resolved_kind,
        )


class ProjectDetail(ProjectSummary):
    timeline: dict
    #: 时间轴内容指纹（后端算）。成片复用按它比较，不看版本号有没有 +1
    timeline_hash: str = ""

    @classmethod
    def of(cls, record: ProjectRecord) -> "ProjectDetail":
        return cls(
            id=record.id,
            title=record.title,
            version=record.version,
            status=record.status,
            output=record.output,
            created_at=record.created_at,
            updated_at=record.updated_at,
            kind=record.resolved_kind,
            timeline=record.timeline,
            timeline_hash=timeline_fingerprint(record.timeline),
        )


class SaveTimelineResponse(BaseModel):
    version: int


class ConflictResponse(BaseModel):
    """版本冲突。带上服务端版本号，前端才能提示"已被其他窗口修改"。"""

    error: str
    server_version: int


class CanvasSize(BaseModel):
    w: int
    h: int


class RenderResponse(BaseModel):
    """出片结果。

    warnings 一定要带上：转换时"哪些设置暂时没生效"要告诉用户，
    只打印在服务端日志里等于没说。
    """

    output: str
    filename: str
    frames: int
    canvas: CanvasSize
    elapsed_sec: float
    size_bytes: int
    warnings: list[str] = Field(default_factory=list)
    #: 这次成片叠了哪些角标（复用判断要用；空串 = 没叠）
    render_key: str = ""
    #: 导出到了哪个文件夹（只有带导出参数时才有）
    export: ExportResult | None = None


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str


class MediaAssetResponse(BaseModel):
    """素材库里一条视频，带探测参数和"是不是空镜素材"。

    前端选源片时过滤 `is_material`；手动挑空镜时只留 `is_material`。
    `category_short` 是分类的界面短名（配置里给的）。
    """

    asset_id: str
    filename: str
    width: int
    height: int
    fps: str
    frames: int
    duration_sec: float
    has_audio: bool
    project: str = ""
    category: str = ""
    category_short: str = ""
    is_material: bool = False
    content_hash: str = ""
    profiled: bool = False
    used_elsewhere: bool = False


class SetSourceRequest(BaseModel):
    asset_id: str
    start_frame: int = Field(default=0, ge=0)


class TimelineResponse(BaseModel):
    """存时间轴/换源片之后，把新的版本号和长度一起回去。

    前端要拿 version 去存下一次，拿 duration_frames 去刷新界面。
    """

    version: int
    duration_frames: int
    fps: str
    canvas: dict
    base: dict


class MatchPieceResponse(BaseModel):
    """一段素材落在成片哪几帧，属于哪个分类。"""

    asset_id: str
    filename: str
    category: str
    category_short: str
    start_frame: int = 0
    end_frame: int = 0
    start_sec: float
    end_sec: float
    src_in_frame: int = 0


class MatchSegmentResponse(BaseModel):
    """原片的一个空镜镜头，以及它被换成了什么。"""

    start_frame: int
    end_frame: int
    start_sec: float
    end_sec: float
    duration_sec: float
    script: str
    scene: str
    strategy: str
    mode: str
    category: str
    category_short: str
    pieces: list[MatchPieceResponse] = Field(default_factory=list)


class MatchJobResponse(BaseModel):
    """提交配镜任务：马上返回 job_id，前端轮询 /jobs/{id}。"""

    job_id: str
    status: str
    #: 排队位次（0=马上/正在跑；>=1=前面还有几条没完成）；前端气泡可叠加显示
    queue_position: int = 0
    message: str = ""


class ApplyPlanRequest(BaseModel):
    """采纳某个配镜任务的方案。

    overrides：段下标 → 手动换的素材 asset_id。
    skips：段下标 → 这一段保留原空镜，不换、也不补字幕（界面上的 X）。
    merges：把连续几段合并成一条更长的空镜，如 [[2, 3, 4]]（段下标从 0 开始）。
    subtitles_mode：regenerate=从文案重建替换段字幕（旧行为，默认）；
                    keep=保留时间轴里现有的字幕行，只删掉不再被空镜盖住的。
    """

    version: int = Field(ge=1)
    job_id: str
    overrides: dict[str, str] = Field(default_factory=dict)
    skips: list[int] = Field(default_factory=list)
    merges: list[list[int]] = Field(default_factory=list)
    subtitles_mode: Literal["regenerate", "keep"] = "regenerate"


class ApplyPlanResponse(BaseModel):
    """采纳结果：新版本号 + 写了多少段/多少条字幕 + 提醒。"""

    version: int
    brolls: int
    subtitle_lines: int
    warnings: list[str] = Field(default_factory=list)


class JobResponse(BaseModel):
    """后台任务状态。done 时 result 是分镜计划。

    排队中的任务 status 仍是 running（前端只认 running/done/failed），
    靠 queue_position/message/queued_sec 区分"在跑"还是"排队中"。
    """

    job_id: str
    kind: str
    status: str
    progress: int
    message: str = ""
    error: str = ""
    result: dict | None = None
    #: 排队位次（0=正在跑/已结束；>=1=前面还有几条没完成）
    queue_position: int = 0
    #: 排队等待秒数（开始执行后冻结）
    queued_sec: float = 0.0
