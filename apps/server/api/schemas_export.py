"""导出相关的入参出参。

「导出设置」和「渲染」分开两个模型：渲染接口带 body 时才算一次导出，
不带 body 就是老行为（不加角标、直接落工程目录），这样老前端不用改。
"""

from pydantic import BaseModel, Field


class RenderExportRequest(BaseModel):
    """导出参数。字段都可省略，省略就是老行为。"""

    #: 成片文件名（不含路径）。空 = 用默认名「工程标题_成片」
    filename: str = ""
    #: 导出到哪个文件夹。空 = 工程自己的成片目录
    folder: str = ""
    logo: bool = False
    #: 三款内置 LOGO 之一（logo / logo_banner_red / logo_banner_white）；空 = 默认 logo
    logo_key: str = ""
    #: tencent / bytedance / 空（空 = 不加警示语；界面是必选的，这里只做后端兜底）
    warning: str = ""
    #: 渲染前工程的版本号。给了就校验，防止拿旧时间轴出一版
    version: int | None = Field(default=None, ge=1)
    #: 导出画布尺寸。都不给 = 用工程/源片画布（定案 #7）；给就必须两个都给。
    canvas_w: int | None = Field(default=None, ge=16, le=8192)
    canvas_h: int | None = Field(default=None, ge=16, le=8192)
    #: 成片输出帧率，"25"/"30"/"60"/"30000/1001" 这种。空 = 跟工程帧率一样。
    fps: str = ""


class RenderSegmentRequest(BaseModel):
    """只渲一段；帧号是整条时间轴上的半开区间 [start_frame, end_frame)。"""

    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)
    version: int | None = Field(default=None, ge=1)


class ExportJobRequest(RenderExportRequest):
    """一键出片 job：要套用哪个配镜任务的方案（空 = 用最近一次方案快照）。

    自动出片页：apply_plan / rebuild_subtitles 都是 True（写方案 + 重建字幕 + 渲染）。
    手动导出弹窗：两个都 False —— 时间轴和字幕已经编辑好了，只要渲染这一趟。
    """

    job_id: str = ""
    apply_plan: bool = True
    rebuild_subtitles: bool = True


class ExportSettingsBody(BaseModel):
    """导出前预检只看画面设置；文件名/文件夹不影响画面。"""

    logo: bool = True
    logo_key: str = ""
    warning: str = "tencent"
    #: 和出片同一套画布：不给 = 工程/源片画布
    canvas_w: int | None = Field(default=None, ge=16, le=8192)
    canvas_h: int | None = Field(default=None, ge=16, le=8192)


class OverlayBox(BaseModel):
    """图片内容在画面里的占比，给导出弹窗裁小预览、给预检算重叠用。"""

    x: float
    y: float
    w: float
    h: float


class OverlayChoice(BaseModel):
    """一张角标在界面上的展示信息。"""

    key: str
    label: str
    preview_url: str
    #: LOGO 默认勾上；警示语靠 default_warning，不看这个
    default_on: bool = False
    box: OverlayBox | None = None


class ExportOptionsResponse(BaseModel):
    """导出弹窗打开时要的数据：默认值 + 上次用过的设置。"""

    default_folder: str
    default_filename: str
    logo: OverlayChoice
    #: 可选的 LOGO 样式（至少含默认款）；旧前端只读 logo 也不受影响
    logo_options: list[OverlayChoice] = Field(default_factory=list)
    warnings: list[OverlayChoice]
    default_warning: str
    last: dict | None = None


class ExportCheckResponse(BaseModel):
    """预检结果。problems 非空时不该让用户导出。"""

    ok: bool
    problems: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ExportResult(BaseModel):
    """导出到了哪个文件。"""

    path: str
    folder: str
    filename: str
    renamed: bool = False


class PickFolderResponse(BaseModel):
    """本机文件夹选择框的结果。取消时 cancelled=true，不报错。"""

    path: str | None = None
    cancelled: bool = False


class FolderItem(BaseModel):
    """一个子文件夹（或"电脑/桌面/下载"这类入口）。"""

    name: str
    path: str


class FolderListing(BaseModel):
    """导出弹窗里自己画的文件夹浏览器：当前目录 + 子目录 + 上级。"""

    path: str = ""
    parent: str | None = None
    #: path 为空时给"盘符 + 常用位置"入口
    roots: list[FolderItem] = Field(default_factory=list)
    items: list[FolderItem] = Field(default_factory=list)
