"""片子说了什么：把画面上的字幕收成一条时间线，再按区间取文案。

为什么要它：配镜要回答"这一段在讲什么"。视频把口播文案烧在画面上了，读出来就是它。

**每一条字幕的起止是"屏幕上真的换字的那一帧"**，由 `caption_track` 本地逐帧比像素
找出来。⚠️ 别拿"每 1.5 秒问一次模型"的采样点当起点 —— 实测最多晚 53 帧（1.77 秒），
烧成字幕完全跟不上音频。

**每条字幕就是一句话**，所以它同时也是配镜的粒度：按句配，20 秒的长段才不会被
一条素材盖到底。
"""

from dataclasses import dataclass

# 拼成一句话时的分隔。字幕本身不带标点（是画面上的大字），
# 拼起来不加分隔会连成一坨，人看和模型看都费劲。
JOINER = "，"


@dataclass(frozen=True)
class Caption:
    """一条字幕：屏幕上是这几个字，从第几帧停到第几帧。text 为空 = 那阵子没大字幕。"""

    start_frame: int
    end_frame: int
    text: str = ""

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame

    def overlaps(self, start_frame: int, end_frame: int) -> bool:
        """跟 [start_frame, end_frame) 有没有交叠（半开区间）。"""
        return self.start_frame < end_frame and self.end_frame > start_frame

    def to_dict(self) -> dict:
        return {"start_frame": self.start_frame, "end_frame": self.end_frame,
                "text": self.text}

    @classmethod
    def from_dict(cls, data: dict) -> "Caption":
        start = int(data.get("start_frame", data.get("frame", 0)))
        return cls(start_frame=start, end_frame=int(data.get("end_frame", start)),
                   text=str(data.get("text", "")))


@dataclass(frozen=True)
class VideoScript:
    """一条片子的口播文案，按帧号排队。"""

    asset_id: str
    captions: tuple[Caption, ...] = ()

    @property
    def spoken(self) -> list[str]:
        """整条片子说的话，相邻重复已合并。"""
        return _merged(self.lines_between(0, 1 << 30))

    def captions_between(self, start_frame: int, end_frame: int) -> list[Caption]:
        """[start_frame, end_frame) 里出现的字幕（有交叠就算，半开区间）。"""
        return [caption for caption in self.captions
                if caption.overlaps(start_frame, end_frame)]

    def lines_between(self, start_frame: int, end_frame: int) -> list[str]:
        """区间里说的话，相邻重复已合并。"""
        return _merged([caption.text
                        for caption in self.captions_between(start_frame, end_frame)])

    def text_between(self, start_frame: int, end_frame: int) -> str:
        """配镜要用的那一句：把区间里说的话连起来。"""
        return JOINER.join(self.lines_between(start_frame, end_frame))

    def to_dict(self) -> dict:
        return {"asset_id": self.asset_id,
                "captions": [caption.to_dict() for caption in self.captions]}

    @classmethod
    def from_dict(cls, data: dict) -> "VideoScript":
        return cls(
            asset_id=str(data["asset_id"]),
            captions=tuple(Caption.from_dict(item) for item in data.get("captions") or []),
        )


def _merged(texts: list[str]) -> list[str]:
    """去掉空的和相邻重复的。

    **只合并相邻的**：同一句话隔了一段又出现一次，是片子里真的说了两遍，
    不能当成一次。
    """
    merged: list[str] = []
    for text in texts:
        if not text or (merged and merged[-1] == text):
            continue
        merged.append(text)
    return merged
