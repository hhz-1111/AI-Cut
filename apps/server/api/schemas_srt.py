"""SRT 字幕导入 / 字幕重建 / 样式重量的入参-出参。

单独一个文件：这些是编辑器字幕面板的独立小功能，
不属于工程/采纳/渲染那几套模型。
"""

from pydantic import BaseModel, Field


class ImportSrtRequest(BaseModel):
    """导入 SRT：version 是乐观锁，content 是 SRT 原文（前端读文件拿到的字符串）。"""

    version: int = Field(ge=1)
    content: str


class ImportSrtResponse(BaseModel):
    """导入结果：新版本号 + 写进去的字幕行 + 裁剪/跳过提醒。"""

    version: int
    lines: list[dict]
    warnings: list[str] = Field(default_factory=list)


class RebuildSubtitlesRequest(BaseModel):
    """从源片文案重建字幕：只靠乐观锁版本号，不改内容。"""

    version: int = Field(ge=1)


class RebuildSubtitlesResponse(BaseModel):
    """重建结果：新版本号 + 重建后的字幕行 + 提醒。"""

    version: int
    lines: list[dict]
    warnings: list[str] = Field(default_factory=list)


class MeasureStyleRequest(BaseModel):
    """重新量字幕样式：不改文字，只改 style 和逐行覆盖。"""

    version: int = Field(ge=1)


class MeasureStyleResponse(BaseModel):
    """样式重量结果：新版本号 + 主样式 + 逐行覆盖 + 提醒。"""

    version: int
    style: dict | None = None
    line_styles: dict[str, dict] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
