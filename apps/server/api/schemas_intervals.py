"""手动编辑器"直接写空镜区间"接口的入参。

单独一个文件（跟 schemas.py 分开）：区间编辑是独立的一块功能，
它不是"plan 段"那套的变体 —— apply-plan 的请求模型还在 schemas.py 里。
"""

from typing import Literal

from pydantic import BaseModel, Field


class BrollIntervalRequest(BaseModel):
    """编辑器里的一个空镜区间（半开 [start_frame, end_frame)）。"""

    start_frame: int
    end_frame: int
    asset_id: str
    #: 素材从第几帧开始用（素材原生帧，不是工程帧）。0 = 素材开头（旧行为）。
    src_in_frame: int = Field(default=0, ge=0)
    category: str = ""
    category_short: str = ""
    #: ai = 由 AI 方案原样带过来的区间；manual = 用户新画/拖过的区间
    origin: Literal["ai", "manual"] = "manual"


class SaveBrollIntervalsRequest(BaseModel):
    """直接写回空镜区间：人工拖边界/新增/拆分/合并/删除后调用。

    intervals 要按 start_frame 排好、互不重叠、不超出总时长、每段至少 8 帧；
    空列表表示全部恢复原片画面（字幕也清空）。
    subtitles_mode：keep=只动 broll、保留用户改过的字幕（最保守）；
                    retime=保留文字、把字幕夹进新区间、空出来的地方按文案补（旧逻辑）；
                    follow=字幕跟着空镜走：整段平移就平移、拉长补行、缩短夹紧、区间没了行也删；
                    clamp=只做 follow 的平移/夹紧/删行，**不按文案生成新行**（P0 起编辑器拖/移/删/保留默认用它）；
                    fixed=拆段/合段/换素材用这个：覆盖范围没变，字幕数据原样不动；
                    regenerate_changed=区间没变的段保留字幕，改过的段从文案重建。
    """

    version: int = Field(ge=1)
    intervals: list[BrollIntervalRequest] = Field(default_factory=list)
    subtitles_mode: Literal[
        "keep", "retime", "follow", "clamp", "fixed", "regenerate_changed"] = "keep"
    #: 撤销/重做时整份回写字幕快照（含 enabled/style/lines）：删除区间会把行从
    #: 时间轴里删掉，撤销只回区间的话这些行没有数据源、永远回不来。给了就原样落盘，
    #: 不再按模式重算（2026-11-22 修"删除→撤销丢字幕"）。
    subtitles_restore: dict | None = None
