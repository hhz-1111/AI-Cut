"""整行特效的序列帧素材：优先读仓库自带包，其次读本机导入目录。

自带包在 `assets/anim_effects/<序列名>.zip`，随仓库分发，目标机器不用装剪映；
本机从剪映缓存导入的目录（`workspace/assets/jianying_textures`）保留着，
想更新素材、或者自带包缺某个序列时还能顶上。

**内存**：序列以 uint8 原样常驻（金粉 213 帧 512×512 约 223MB），
用到哪帧才转 float32 并预乘；以前一次性转 float32 常驻要 850MB/组（审计 P1-6）。

读图不用 `cv2.imread`：Windows 上中文路径会静默返回 None（踩过）。
"""

import hashlib
import zipfile
from pathlib import Path
from ..project.cache_fs import cache_key

import cv2
import numpy as np

from .effect_params import EffectPreset, SequenceRef


class EffectAssets:
    """按 (序列名, 帧模板) 缓存序列帧；同一工程出片只解码一次。"""

    def __init__(self, texture_root, bundled_root=None) -> None:
        self.texture_root = Path(texture_root) if texture_root else None
        self.bundled_root = Path(bundled_root) if bundled_root else None
        self._cache: dict[tuple[str, str, int], list[np.ndarray]] = {}
        self._hashes: dict[tuple[str, int, int], str] = {}

    def sequence(self, ref: SequenceRef) -> list[np.ndarray] | None:
        """读一组序列帧（uint8 原图）：先找自带包，再找本机目录；都没有返回 None。"""
        key = (ref.name, ref.pattern, ref.frames)
        if key in self._cache:
            return self._cache[key]
        frames = self._from_bundle(ref)
        if frames is None:
            frames = self._from_workspace(ref)
        if frames is not None:
            self._cache[key] = frames
        return frames

    def frame(self, ref: SequenceRef, index: int) -> np.ndarray | None:
        """取一帧并转成渲染用的 float32（按 `premultiplied` 预乘 alpha）。"""
        frames = self.sequence(ref)
        if frames is None:
            return None
        image = frames[min(max(index, 0), len(frames) - 1)]
        return _to_float(image, ref.premultiplied)

    def missing(self, preset: EffectPreset) -> list[str]:
        """这套特效缺哪些序列（给中文提醒用）。两个来源都要看。"""
        missing = [ref.name for ref in preset.sequences.values()
                   if self.sequence(ref) is None]
        return sorted(set(missing))

    def digest(self, preset: EffectPreset) -> str:
        """素材指纹：来源 + 包 sha256 / 目录文件信息，换包就重烘。"""
        parts = [f"{ref.name}:{self._source_digest(ref)}"
                 for ref in preset.sequences.values()]
        return cache_key("|".join(parts), digest_len=12)

    def _from_bundle(self, ref: SequenceRef) -> list[np.ndarray] | None:
        path = self._bundle_zip(ref.name)
        if path is None:
            return None
        try:
            with zipfile.ZipFile(path) as archive:
                payloads = [archive.read(ref.pattern % index)
                            for index in range(ref.frames)]
        except (OSError, KeyError, zipfile.BadZipFile):
            return None  # 包坏了或缺帧：退回本机目录，别让出片挂掉
        images = [_decode_bytes(payload) for payload in payloads]
        if any(image is None for image in images):
            return None
        return images

    def _from_workspace(self, ref: SequenceRef) -> list[np.ndarray] | None:
        folder = self._workspace_folder(ref.name)
        if folder is None:
            return None
        frames = []
        for index in range(ref.frames):
            image = _read_image(folder / (ref.pattern % index))
            if image is None:
                return None
            frames.append(image)
        return frames

    def _bundle_zip(self, name: str) -> Path | None:
        if self.bundled_root is None:
            return None
        path = self.bundled_root / f"{name}.zip"
        return path if path.is_file() else None

    def _workspace_folder(self, name: str) -> Path | None:
        if self.texture_root is None:
            return None
        folder = self.texture_root / name
        return folder if folder.is_dir() else None

    def _source_digest(self, ref: SequenceRef) -> str:
        bundled = self._bundle_digest(ref)
        if bundled is not None:
            return bundled
        return self._workspace_digest(ref) or "none"

    def _bundle_digest(self, ref: SequenceRef) -> str | None:
        path = self._bundle_zip(ref.name)
        if path is None:
            return None
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
        except (OSError, zipfile.BadZipFile):
            return None
        expected = {ref.pattern % index for index in range(ref.frames)}
        if not expected <= names:
            return None
        return f"bundled:{self._bundle_sha(path)}"

    def _bundle_sha(self, path: Path) -> str:
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        cached = self._hashes.get(key)
        if cached is None:
            cached = hashlib.sha256(path.read_bytes()).hexdigest()
            self._hashes[key] = cached
        return cached

    def _workspace_digest(self, ref: SequenceRef) -> str | None:
        folder = self._workspace_folder(ref.name)
        if folder is None:
            return None
        files = sorted(item for item in folder.glob("*") if item.is_file())
        size = sum(item.stat().st_size for item in files)
        stamp = max((item.stat().st_mtime_ns for item in files), default=0)
        return f"workspace:{len(files)}:{size}:{stamp}"


def _read_image(path: Path) -> np.ndarray | None:
    if not Path(path).is_file():
        return None
    try:
        buffer = np.fromfile(str(path), np.uint8)
    except OSError:
        return None
    return cv2.imdecode(buffer, cv2.IMREAD_UNCHANGED)


def _decode_bytes(payload: bytes) -> np.ndarray | None:
    """zip 里读出来的 PNG 字节直接解码，不落盘（素材包只读一次进内存）。"""
    return cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_UNCHANGED)


def _to_float(image: np.ndarray, premultiplied: bool) -> np.ndarray:
    """uint8 原图 → float32；彩色图统一成 RGBA，按需预乘 alpha。"""
    if image.ndim == 2:
        return image.astype(np.float32) / 255.0
    if image.shape[2] == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    rgba = cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0
    if premultiplied:
        rgba[:, :, :3] *= rgba[:, :, 3:4]
    return rgba
