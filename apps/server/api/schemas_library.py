"""素材库页面用的入参出参（契约 v1 第 1 节）。

跟 schemas.py 分开：那边是工程/时间轴/任务的接口，这边是素材库。两个页面
各自演化时互不牵连。
"""

from pydantic import BaseModel, Field


class MaterialItem(BaseModel):
    """素材库一条。旧 MediaAssetResponse 的字段全在，新的都是 additive。"""

    asset_id: str
    filename: str
    width: int
    height: int
    fps: str
    frames: int
    duration_sec: float
    has_audio: bool
    project: str
    category: str
    category_short: str
    #: 库里目录跟配置对不上时的提示（目前只有"未登记的子目录按父分类使用"）。
    #: 空串 = 没问题。前端拿它显示黄条。
    category_warning: str = ""
    is_material: bool
    content_hash: str
    profiled: bool
    used_elsewhere: bool
    summary: str
    tags: list[str] = Field(default_factory=list)
    intents: list[str] = Field(default_factory=list)
    on_screen_text: str
    # —— AI 补充的画面属性（分类是用户定的，这些只帮着挑得更准）——
    people: str = ""
    roles: str = ""
    scene_scale: str = ""
    setting: str = ""
    action: str = ""
    shot_notes: str = ""
    #: AI 怀疑更像哪个分类（只给用户提示，不参与配镜）
    suggested_category: str = ""
    conflict_reason: str = ""
    uploaded_by: str
    uploaded_at: str
    added_at: str
    used_count: int


class UploadedMaterial(MaterialItem):
    """上传结果 = MaterialItem + 可选的重复提示。"""

    duplicate_of: str = ""


class CategoryFacet(BaseModel):
    name: str
    short: str
    count: int


class NameFacet(BaseModel):
    name: str
    count: int


class MaterialFacets(BaseModel):
    categories: list[CategoryFacet] = Field(default_factory=list)
    tags: list[NameFacet] = Field(default_factory=list)
    unprofiled: int
    total: int


class MaterialPage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[MaterialItem] = Field(default_factory=list)
    facets: MaterialFacets


class LibraryCategoryChild(BaseModel):
    """子分类（一层）：`name` 是完整路径，`count`/`unprofiled` 只算直属素材。

    父级的总数是前端自己"直属 + 子级求和"算的，后端不汇总 —— 不然会重复计数。
    """

    name: str
    short: str
    count: int
    unprofiled: int


class CategoryOverview(BaseModel):
    """素材库侧边栏的一个分类。

    ⚠️ 口径（2026-11-08 和前端对齐）：`count` 只算**直属**素材；子级单独放在
    `children` 里，前端自己求和显示父级总数。配置没有子分类时 `children` 是空列表。
    """

    name: str
    short: str
    count: int
    unprofiled: int
    children: list[LibraryCategoryChild] = Field(default_factory=list)


class ProjectOverview(BaseModel):
    id: str
    teacher: str
    teachers: list[str] = Field(default_factory=list)
    total: int
    unprofiled: int
    categories: list[CategoryOverview] = Field(default_factory=list)


class LibraryOverview(BaseModel):
    projects: list[ProjectOverview] = Field(default_factory=list)
    total: int
    unprofiled: int


class TrashedItem(BaseModel):
    trash_id: str
    asset_id: str
    filename: str
    project: str
    category: str
    trashed_at: str
    uploaded_by: str


class TrashPage(BaseModel):
    items: list[TrashedItem] = Field(default_factory=list)


class CategoryCreateRequest(BaseModel):
    project: str
    name: str
    #: 画面细节说明：AI 读素材的判定标准，必填
    note: str = ""


class CreatedCategory(BaseModel):
    name: str
    short: str
    note: str


class CategoryCreated(BaseModel):
    project: str
    category: CreatedCategory


class StagedMaterial(BaseModel):
    """暂存区里一条待确认的上传：首帧、AI 给的分类建议、以及为什么这么建议。"""

    staging_id: str
    filename: str
    project: str
    thumb_url: str
    suggested_category: str = ""
    suggest_why: str = ""
    summary: str = ""
    intentions: list[str] = Field(default_factory=list)
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    warnings: list[str] = Field(default_factory=list)
    duplicate_of: str = ""


class StageConfirmItem(BaseModel):
    staging_id: str
    category: str


class StageConfirmRequest(BaseModel):
    """确认上传：人改过分类之后，按这个清单往素材库里搬。"""

    project: str
    items: list[StageConfirmItem] = Field(default_factory=list)
    uploader: str = ""


class StageFailure(BaseModel):
    staging_id: str
    reason: str


class StageConfirmResult(BaseModel):
    uploaded: list[UploadedMaterial] = Field(default_factory=list)
    failed: list[StageFailure] = Field(default_factory=list)


class CategoryDeleted(BaseModel):
    """删分类的结果：trashed 是跟着进了回收站的素材条数。

    删父分类时 `category_scope` 里的子分类一起删：
    subcategories = 连带删掉的子分类数，materials = 实际进回收站的素材条数
    （和 trashed 同值，单独给一个语义更直白的名字，前端确认框要显示）。
    """

    project: str
    category: str
    trashed: int
    subcategories: int = 0
    materials: int = 0


class MaterialMoveRequest(BaseModel):
    asset_ids: list[str] = Field(default_factory=list)
    project: str
    category: str


class MaterialMoveFailure(BaseModel):
    asset_id: str
    reason: str


class MaterialMoveResult(BaseModel):
    moved: list[MaterialItem] = Field(default_factory=list)
    failed: list[MaterialMoveFailure] = Field(default_factory=list)


class ProjectCreateRequest(BaseModel):
    """新建素材库项目。template 是照哪个项目抄分类。"""

    id: str
    teacher: str = ""
    keywords: list[str] = Field(default_factory=list)
    template: str = ""


class ProjectCreated(BaseModel):
    project: str
    categories: int
