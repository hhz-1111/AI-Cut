"""工程存成 JSON 文件。

一个工程一个文件夹，folder/project.json。为什么不用数据库：
现在只有一个本地用户，SQLite 带来的迁移和锁的复杂度比收益大。
将来多用户/上云时换一个实现就行（见 domain/project/repository.py 的接口）。

并发用 version 号做乐观锁：两个人同时改，后保存的那个会拿到冲突，
而不是默默把前一个人的改动覆盖掉。这对"同一个工程开两个窗口"很常见。
"""

import json
import re
import shutil
import uuid
from pathlib import Path
from .json_io import read_json, write_json_atomic

from ...domain.project.models import (
    KIND_CHOICES,
    KIND_REWORK,
    TITLE_MAX_CHARS,
    ProjectRecord,
    now_iso,
)
from ...domain.project.repository import ProjectNotFound, ProjectRepository, VersionConflict
from . import history, manifest

PROJECT_FILE = "project.json"

# id 会拼进文件路径，所以必须掐死字符集 —— 不然 "../../x" 这种能跑到目录外面去
SAFE_ID = re.compile(r"^prj_[0-9a-f]{12}$")


class FileProjectRepository(ProjectRepository):
    def __init__(self, root, clock=now_iso) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        # 时钟可以换掉：测试要造"先改的"和"后改的"，真等到秒数跳过去太不靠谱
        self.clock = clock

    def create(self, title: str, timeline: dict,
               kind: str = KIND_REWORK) -> ProjectRecord:
        if kind not in KIND_CHOICES:
            raise ValueError(
                f"工程类型不认识：「{kind}」，只能是「{'」「'.join(KIND_CHOICES)}」")
        stamp = self.clock()
        record = ProjectRecord(
            id=f"prj_{uuid.uuid4().hex[:12]}",
            title=_clean_title(title),
            timeline=dict(timeline),
            created_at=stamp,
            updated_at=stamp,
            kind=kind,
        )
        # 时间轴里那份 project_id 必须和工程 id 对齐，不然导出时对不上号
        record.timeline["project_id"] = record.id
        self._write(record)
        history.record(self.root, record.id, record.version, record.timeline)
        return record

    def get(self, project_id: str) -> ProjectRecord:
        return ProjectRecord.from_dict(self._read_json(project_id))

    def list_all(self, kind: str = "") -> list[ProjectRecord]:
        records = [self.get(path.parent.name) for path in self._project_files()]
        if kind:
            records = [record for record in records if record.resolved_kind == kind]
        return sorted(records, key=lambda item: item.updated_at, reverse=True)

    def save_timeline(self, project_id: str, timeline: dict, version: int) -> ProjectRecord:
        record = self.get(project_id)
        if record.version != version:
            raise VersionConflict(
                f"这个工程已经被别处改过了（现在是第 {record.version} 版，"
                f"你手上是第 {version} 版）",
                server_version=record.version,
            )

        previous = record.timeline
        record.timeline = dict(timeline)
        record.timeline["project_id"] = record.id
        record.version = version + 1
        record.updated_at = self.clock()
        # manifest 只记"引用了哪些源片/空镜素材 + 成片信息"（GC/删工程用），
        # 字幕文字/样式改动不影响它：跳过读旧清单 + 重算指纹 + 重写 2KB。
        # 老工程还没有清单时必须补一份（不然删工程/GC 找不到引用）。
        references_changed = _references_changed(previous, record.timeline)
        self._write(record, sync_manifest=references_changed
                    or not manifest.exists(self.root, record.id))
        history.record(self.root, record.id, record.version, record.timeline)
        return record

    def set_status(self, project_id: str, status: str) -> ProjectRecord:
        record = self.get(project_id)
        record.status = status
        record.updated_at = self.clock()
        self._write(record)
        return record

    def set_output(self, project_id: str, output: dict) -> ProjectRecord:
        record = self.get(project_id)
        record.output = dict(output)
        record.updated_at = self.clock()
        self._write(record)
        return record

    def rename(self, project_id: str, title: str) -> ProjectRecord:
        record = self.get(project_id)
        record.title = _clean_title(title)
        record.updated_at = self.clock()
        self._write(record)
        return record

    def delete(self, project_id: str) -> None:
        folder = self._folder(project_id)
        if not folder.is_dir():
            raise ProjectNotFound(f"工程 {project_id} 不存在")
        shutil.rmtree(folder)

    def _folder(self, project_id: str) -> Path:
        if not SAFE_ID.match(str(project_id)):
            raise ProjectNotFound(f"工程 id 长得不对：{project_id}")
        return self.root / project_id

    def _project_files(self) -> list[Path]:
        return [path for path in self.root.glob(f"*/{PROJECT_FILE}") if path.is_file()]

    def _read_json(self, project_id: str) -> dict:
        path = self._folder(project_id) / PROJECT_FILE
        if not path.is_file():
            raise ProjectNotFound(f"工程 {project_id} 不存在（找不到 {path}）")

        try:
            return read_json(path)
        except json.JSONDecodeError as exc:
            raise ProjectNotFound(
                f"工程 {project_id} 的文件坏了，读不出来：{exc}"
            ) from exc

    def _write(self, record: ProjectRecord, sync_manifest: bool = True) -> None:
        folder = self._folder(record.id)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / PROJECT_FILE

        # 先写临时文件再改名：写到一半断电也不会留下半个坏工程
        write_json_atomic(target, record.to_dict())
        if not sync_manifest:
            return
        # 草稿清单跟着刷：工程本体一改，manifest 里的素材/成片就对得上。
        # 清单只是索引：写不进去不该让工程保存失败。
        try:
            manifest.sync(self.root, record)
        except OSError:
            pass


def _references_changed(previous: dict, current: dict) -> bool:
    """manifest 关心的只有源片/空镜素材引用；这些没变就不用重写清单。"""
    return any(previous.get(key) != current.get(key) for key in ("base", "brolls"))


def _clean_title(title: str) -> str:
    clean = (title or "").strip() or "未命名工程"
    return clean[:TITLE_MAX_CHARS]
