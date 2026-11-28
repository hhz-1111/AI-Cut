"""从 asset_id 找到文件。

时间轴里只有 asset_id，没有路径 —— 这样工程文件才能整体搬走、才能给团队复用
（TECH_DESIGN §1142：不要把绝对路径写进工程文件）。中间那层"素材库"是蓝图 EPIC-6，
还没做，所以这里先定接口、给一个能用的临时实现。

放 domain 是因为"一个 id 指向哪个文件"是业务概念，跟文件存在本地盘还是 S3 无关。
将来接 S3，只需要在 infra 加一个实现，这里一行不用改。
"""

from dataclasses import dataclass, field

MEDIA_VIDEO = "video"
MEDIA_AUDIO = "audio"


class AssetNotFound(LookupError):
    """这个 id 在素材库里找不到。消息要说人话，指出是哪个 id。"""


class AssetWrongKind(ValueError):
    """素材类型不对：空镜位置上放了一条音频这种。"""


@dataclass(frozen=True)
class MediaDetails:
    """素材探测出来的事实。转换器只需要这几样。

    kind 由探测方（infra）判断并写进来，别让这里去猜 ——
    "没有画面就是音频"这种猜法会把带音轨的 MP4 误判成音频。

    fps 用字符串（"30" 或 "29.97"），跟时间轴 JSON 里的形状一致，
    免得这里转一次、那边又转一次，两边还不一样。
    """

    width: int
    height: int
    frame_count: int
    has_audio: bool
    has_video: bool = True
    fps: str = "30"

    @property
    def kind(self) -> str:
        return MEDIA_VIDEO if self.has_video else MEDIA_AUDIO


def asset_id_of(broll) -> str:
    """空镜引用的素材 id。空镜没挂素材是常见情况，返回空串而不是炸掉。"""
    return str(broll.asset.get("asset_id", "") or "")


class AssetResolver:
    """把 asset_id 翻成文件。这是接口，具体实现见 infra。

    name_of 单独一个方法，是为了报错能说"素材 ast_broll_778 找不到"，
    而不是干巴巴一个 id —— 剪辑师看 id 不知道那是哪一段。
    """

    def path_of(self, asset_id: str) -> str:
        raise NotImplementedError

    def name_of(self, asset_id: str) -> str:
        return asset_id

    def guarantees_existence(self) -> bool:
        """返回的路径包不包"文件真的在"。

        管道里不重复检查同一件事：素材库扫盘时已经确认过文件在不在，
        转换器就不该再去碰文件系统 —— 那样转换器就没法用假数据测了。
        """
        return False


class MediaProbe:
    """问一个媒体文件：多宽多高、多少帧、有没有声音。

    做成接口是因为探测要调 ffprobe（那是 infra 的事），而转换器是纯逻辑。
    接口窄到只有这一个方法 —— 转换器不需要知道关键帧、响度这些。
    """

    def details_of(self, path: str) -> MediaDetails:
        raise NotImplementedError


class FontProvider:
    """把字幕要用的字体准备到渲染工作目录，返回滤镜能用的相对目录名。

    为什么要这么绕：ffmpeg 的 `ass` 滤镜接不了 Windows 绝对路径
    （盘符冒号被当分隔符，实测三种转义全失败，见 docs/ENV_VERIFIED.md §3.8）。
    只能把字体拷到工作目录，滤镜里写相对目录名。

    做成接口的理由同 AssetResolver：拷文件是基础设施的事，
    转换器只管"字体准备好了没、叫什么"。测的时候给个假的就行，
    不用真去碰文件系统。
    """

    def prepare(self, workdir) -> str:
        """返回工作目录内的相对目录名，比如 "fonts"。没有字体就给空串。"""
        raise NotImplementedError

    def advance_of(self, label: str, text: str) -> float | None:
        """这段文字按这个字体的总 advance（em）。读不到返回 None，调用方退回估算。"""
        return None


@dataclass
class MapAssetResolver(AssetResolver):
    """按 id 直接给路径。测试、小工程、命令行演示都用这个。

    另外还能给"显示名"，纯粹为了报错好读。
    verified=True 表示"这些路径是我核实过的"，转换器就不会再去碰文件系统。
    """

    paths: dict[str, str] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    verified: bool = False

    def path_of(self, asset_id: str) -> str:
        path = self.paths.get(asset_id)
        if not path:
            raise AssetNotFound(f"素材 {self.name_of(asset_id)} 找不到，请重新指定文件路径")
        return path

    def name_of(self, asset_id: str) -> str:
        return self.names.get(asset_id, asset_id)

    def guarantees_existence(self) -> bool:
        return self.verified


def collect_asset_ids(timeline) -> list[str]:
    """这个工程用到的所有素材 id，去重。

    顺序是"源片 → 空镜 → 音轨"，测试和日志里看着顺眼。
    """
    ids: list[str] = []

    def add(asset_id) -> None:
        text = str(asset_id or "")
        if text and text not in ids:
            ids.append(text)

    add(timeline.base.get("asset_id"))
    for broll in timeline.brolls_sorted():
        add(broll.asset.get("asset_id"))
    for track in timeline.audio_tracks:
        add(track.asset_id)

    return ids
