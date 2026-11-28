"""字体接口的出参。

跟 `schemas.py` 分开：字体列表是编辑器样式面板用的独立小接口，
不属于工程/渲染那一套模型。
"""

from pydantic import BaseModel


class FontChoiceResponse(BaseModel):
    """一款可用字体：用户看到的名字 + libass 认的内部名 + 说明。"""

    label: str
    internal: str
    note: str = ""
