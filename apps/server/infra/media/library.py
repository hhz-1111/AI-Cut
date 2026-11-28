"""素材库：按「项目 / 分类 / 文件名」索引本地文件夹，把 asset_id 翻成绝对路径。

用户 2026-10-17 把库改成了两级（`library/项目/分类/素材.mp4`），所以 **asset_id 不再
等于文件名**：不同项目、不同分类下会出现同名文件（实测 99 个文件里 15 组同内容、还有
不同内容但同名的），文件名当 id 必然撞。现在的规则：

  · 库根下的文件：还是 **文件名去后缀**（老素材、源片，保持兼容）
  · 子目录里的文件：**相对路径去后缀**（`普拉提/示例老师甲老师动作/10月17日 (1)(2)`）
  · `manifest.json` 仍然可以指定任意 id → 相对路径（文件名当不了 id 时才用它）

放在项目根下、或者放在没登记成"空镜分类"的目录（比如 `瑜伽/测试素材/`）里的视频
算**源片**，不能拿去当空镜 —— 用户明确要求源片和空镜分开放。
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from ...domain.render.assets import MEDIA_AUDIO, MEDIA_VIDEO, AssetNotFound, AssetResolver
from ...domain.video.project import ProjectCatalog, is_material, location_of
from .probe import ProbeError, probe
from .scan_cache import remember, signature_of

# 素材库里认这些后缀。认不出的文件直接忽略，不报错 —— 库里可能躺着别的东西。
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".m4v", ".webm")
AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".wav", ".flac")
MEDIA_SUFFIXES = VIDEO_SUFFIXES + AUDIO_SUFFIXES

MANIFEST_NAME = "manifest.json"

@dataclass(frozen=True)
class LibraryEntry:
    """库里一个文件的身份：id、绝对路径、以及它在哪个项目的哪个分类下。"""

    asset_id: str
    path: Path
    filename: str
    project: str = ""
    category: str = ""

    @property
    def is_root(self) -> bool:
        return not self.project

@dataclass(frozen=True)
class MediaAsset:
    """素材库里一条能当源片用的视频，带探测出来的参数。

    空镜素材也一起列出来（`is_material=True`）：前端选源片时过滤掉，
    手动给某一段挑素材时还要用；分类短名给界面显示。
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
    #: 文件内容指纹。素材画像缓存按它存；接口用它判断"这条有没有画像"。
    content_hash: str = ""
    profiled: bool = False
    used_elsewhere: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["duration_sec"] = round(self.duration_sec, 2)
        return data

class FileLibraryFactory:
    """按需要哪些素材，去一个文件夹里建素材库。

    一次把要用的 id 全收下来，是因为扫文件夹是批发活：
    一集片子几十个空镜，一个个查等于把同一个文件夹扫几十遍。

    库根由配置给（见 infra/config.py），不写死。
    """

    def __init__(self, root) -> None:
        self.root = Path(root)

    def __call__(self, asset_ids) -> LocalLibrary:
        library = LocalLibrary.scan(self.root)
        missing = [asset_id for asset_id in asset_ids if not library.has(asset_id)]
        if missing:
            raise AssetNotFound(
                f"素材库里没有这些素材：{'、'.join(missing)}（库根 {self.root}）。"
                f"请把它们放进素材文件夹，或者改一下素材 id"
            )
        return library

class LocalLibrary(AssetResolver):
    def __init__(self, root: Path, index: dict[str, Path], names: dict[str, str]) -> None:
        self.root = Path(root)
        self._index = index
        self._names = names
        # 按 asset_id 一次建好 entry 表：entry_of 是详情/素材接口的热点，
        # 不该每次遍历全库重算路径（200 条素材时这是最贵的一步）。
        self._entries = [_entry_of(self.root, asset_id, path)
                         for asset_id, path in sorted(index.items())]
        self._by_id = {entry.asset_id: entry for entry in self._entries}

    @classmethod
    def scan(cls, root, manifest: str = MANIFEST_NAME) -> "LocalLibrary":
        root = Path(root)
        if not root.is_dir():
            raise AssetNotFound(f"素材文件夹不存在：{root}")
        # 指纹必须在扫描前取：扫的过程中库变了，下次就会因指纹对不上而重扫。
        signature = signature_of(root, manifest)

        index: dict[str, Path] = {}
        names: dict[str, str] = {}
        entries = _load_entries(root, manifest)
        # manifest 点到的文件不走"路径当 id"那条路 —— 正因为文件名/路径当不了 id
        # （重名、或者名字和 id 对不上）才写 manifest。**必须先排除再扫**：
        # 否则扫到重名就先报错了，manifest 根本没机会生效（这个顺序错过一次）。
        claimed = {_entry_path(root, relative) for relative in entries.values()}
        claimed = {path for path in claimed if path.is_file()}

        for path in _media_files(root):
            if path in claimed:
                continue
            _add(index, names, _key_of(root, path), path)

        _apply_entries(entries, root, index, names)
        library = cls(root, index, names)
        remember(root, manifest, signature, library)
        return library

    def path_of(self, asset_id: str) -> str:
        path = self._index.get(str(asset_id).lower())
        if path is None:
            raise AssetNotFound(f"素材 {asset_id} 在素材库里找不到（{self.root}）")
        return str(path)

    def name_of(self, asset_id: str) -> str:
        return self._names.get(str(asset_id).lower(), asset_id)

    def has(self, asset_id: str) -> bool:
        return str(asset_id).lower() in self._index

    def guarantees_existence(self) -> bool:
        """扫盘时已经确认过文件在，转换器不用再查一遍。"""
        return True

    def keys(self) -> list[str]:
        return sorted(self._index)

    def entries(self) -> list[LibraryEntry]:
        """带项目/分类的完整清单。配镜和画像都从这里取，别自己拆路径。

        位置按**文件的真实相对路径**算，不按 asset_id 算 —— manifest 起的别名
        可能不带目录，但文件实际躺在某个分类里，位置不能因此丢掉。
        """
        return list(self._entries)

    def entry_of(self, asset_id: str) -> LibraryEntry:
        entry = self._by_id.get(asset_id)
        if entry is None:
            raise AssetNotFound(f"素材 {asset_id} 在素材库里找不到（{self.root}）")
        return entry

def _entry_of(root: Path, asset_id: str, path: Path) -> LibraryEntry:
    """id + 绝对路径 → LibraryEntry；位置按文件的真实相对路径算，不按 id 算。"""
    relative = path.relative_to(root).with_suffix("").as_posix()
    project, category = location_of(relative)
    return LibraryEntry(asset_id=asset_id, path=path, filename=path.name,
                        project=project, category=category)


def media_kind(path) -> str:
    """这个文件里有画面还是只有声音。

    用探测结果判断，不看后缀 —— 改个扩展名不该能骗过我们。
    音视频都有的（口播原片）算视频。
    """
    info = probe(path)
    if info.has_video:
        return MEDIA_VIDEO
    if info.has_audio:
        return MEDIA_AUDIO
    return ""

def describe_assets(root, catalog: ProjectCatalog | None = None,
                    materials_only: bool = False, project: str = "",
                    category: str = "") -> list[MediaAsset]:
    """列出素材库里的视频，带探测参数和"是不是空镜素材"。

    `materials_only=False` 只给源片（选源片用，快）；
    `materials_only=True` 只给空镜素材（手动挑素材用）。
    project/category 用来在**探测前**过滤（手动换素材时只要同项目同分类的），
    不然明明只要几条，每次都要 ffprobe 整个库。
    category 传**顶层分类**时返回它和全部子分类的素材；传 `父/子` 路径只返回那一个子类。
    探测失败的文件跳过而不是整个接口报错 —— 素材库里躺着一个损坏文件，
    不该让整个列表打不开。
    """
    library = LocalLibrary.scan(root)
    assets: list[MediaAsset] = []

    for entry in library.entries():
        material = bool(catalog and is_material(entry.project, entry.category, catalog))
        if material != materials_only:
            continue
        if project and entry.project != project:
            continue
        if category and not _category_matches(entry.category, category,
                                              catalog.by_id(entry.project) if catalog else None):
            continue
        asset = _describe_one(library, entry, catalog)
        if asset is not None:
            assets.append(asset)
    return assets


def _category_matches(actual: str, wanted: str, project) -> bool:
    """分类过滤：传父级 = 父+已登记子类（未登记子目录按父算）；传 `父/子` = 只那一个子类。

    和 domain 的 `Project.category_scope` 同一口径，另外把"未登记子目录"
    先落到 canonical 父级再比 —— 否则库里多一层目录的素材会被筛没（不能丢素材）。
    """
    wanted = str(wanted or "").strip()
    if not wanted:
        return True
    if project is None:
        return actual == wanted
    canonical = project.canonical_category(actual) or actual
    if "/" in wanted:
        return canonical == wanted
    scope = project.category_scope(wanted)
    if not scope:
        return canonical == wanted
    return canonical in scope or actual in scope


def _describe_one(library: LocalLibrary, entry: LibraryEntry,
                  catalog: ProjectCatalog | None) -> "MediaAsset | None":
    path = entry.path
    try:
        info = probe(path)
    except ProbeError:
        return None

    if not info.has_video:
        return None

    material = bool(catalog and is_material(entry.project, entry.category, catalog))
    project = catalog.by_id(entry.project) if catalog else None
    # 未登记的子目录按父分类展示（和素材库列表同一口径），不让它显示成一个不存在的分类。
    category = entry.category
    if project is not None and material:
        category = project.canonical_category(entry.category) or entry.category
    return MediaAsset(
        asset_id=entry.asset_id,
        filename=path.name,
        width=info.video.width,
        height=info.video.height,
        fps=str(info.fps),
        frames=info.frame_count,
        duration_sec=info.duration_sec,
        has_audio=info.has_audio,
        project=entry.project,
        category=category,
        category_short=project.label_of(category) if (project and material) else "",
        is_material=material,
        content_hash=_hash_file(path),
    )

def _hash_file(path: Path) -> str:
    """内容指纹（素材画像缓存按它索引）。按块读，单条素材能到几十 MB。"""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _media_files(root: Path) -> list[Path]:
    return sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in MEDIA_SUFFIXES
    )

def _key_of(root: Path, path: Path) -> str:
    """文件名去后缀 / 相对路径去后缀。库根的直接用文件名，保持老 id 不变。"""
    relative = path.relative_to(root)
    if relative.parent == Path("."):
        return path.stem.lower()
    return relative.with_suffix("").as_posix().lower()

def _add(index: dict[str, Path], names: dict[str, str], key: str, path: Path) -> None:
    existing = index.get(key)
    if existing is not None and existing != path:
        raise AssetNotFound(
            f"素材库里有重名文件：{_label(existing)} 和 {_label(path)}，"
            f"名字都指向「{key}」。\n"
            f"两个办法：改掉其中一个的名字，或者在 {MANIFEST_NAME} 里把它们"
            f"映射成两个不同的 id"
        )
    index[key] = path
    names[key] = path.name

def _label(path: Path) -> str:
    """报错要说清是哪个文件夹下的哪个文件 —— 只报文件名的话，重名的两个文件
    长得一模一样，用户根本找不着该改哪个。"""
    return f"{path.parent.name}/{path.name}"

def _load_entries(root: Path, manifest: str) -> dict:
    target = root / manifest
    if not manifest or not target.is_file():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))

def _entry_path(root: Path, relative) -> Path:
    path = Path(relative)
    return path if path.is_absolute() else root / path

def _apply_entries(entries: dict, root: Path, index: dict[str, Path],
                   names: dict[str, str]) -> None:
    for asset_id, relative in entries.items():
        _add(index, names, str(asset_id).lower(), _entry_path(root, relative))
