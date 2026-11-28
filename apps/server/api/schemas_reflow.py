"""字幕断句重排接口的入参出参。

单独一个文件：这是编辑器预览用的**纯计算**接口，不属于工程/采纳/渲染那几套模型，
塞进 schemas.py 只会让它继续变长。
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReflowLineRequest(BaseModel):
    """一行字幕。除这四个字段外，样式/字级时间等额外字段原样透传。"""

    model_config = ConfigDict(extra="allow")

    id: str = ""
    start_frame: int
    end_frame: int
    text: str

    @model_validator(mode="after")
    def _check_span(self) -> "ReflowLineRequest":
        if self.end_frame <= self.start_frame:
            raise ValueError(
                f"字幕行「{self.id}」的起止不对："
                f"{self.start_frame} → {self.end_frame}")
        return self


class ReflowRequest(BaseModel):
    """重排请求。fps 不传就用工程自己的帧率；字符串/数字都认。

    word_cuts：按 lines 顺序的"词边界提示"（前端 Intl.Segmenter 算的字符下标），
    可选。它只影响断点优先级，越界/非法值由引擎忽略；不传行为跟以前一样。
    """

    lines: list[ReflowLineRequest] = Field(default_factory=list)
    fps: str | float | int | None = None
    word_cuts: list[list[int]] | None = None


class ReflowResponse(BaseModel):
    lines: list[dict]
    changed: bool
