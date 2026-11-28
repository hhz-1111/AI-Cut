"""飞影自己克隆的声音（列表只有名称/参数，没有试听地址）。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Voice:
    voice: str
    title: str
    voice_type: int | None = None
    rate: str = ""
    volume: str = ""
    pitch: str = ""

    def to_dict(self) -> dict:
        return {"voice": self.voice, "title": self.title,
                "type": self.voice_type, "rate": self.rate,
                "volume": self.volume, "pitch": self.pitch}


def voice_of(row: dict) -> Voice:
    voice_type = row.get("type")
    return Voice(voice=str(row.get("voice") or ""),
                 title=str(row.get("title") or ""),
                 voice_type=voice_type if isinstance(voice_type, int) else None,
                 rate=str(row.get("rate") or ""),
                 volume=str(row.get("volume") or ""),
                 pitch=str(row.get("pitch") or ""))
