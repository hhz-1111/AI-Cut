"""新建/删除分类、新建项目：原子写 config/projects.json，并把空镜目录建出来。

这是唯一会改配置文件的接口。两个请求同时改时，后写的不能把先写的吃掉 ——
所以读-改-写整段加**两把锁**：
  · threading.Lock：同一个进程里多个请求排队
  · file_lock（`projects.json.lock`）：**两个进程/两台机器**排队（共享盘要用）

放 infra：它只负责"文件怎么安全地改"，重名/词表这些判断在 domain。
"""

import threading
from pathlib import Path
from .project.json_io import read_json, write_json_atomic

from ..domain.video.project import (
    CatalogWriteError,
    ProjectCatalog,
    add_category,
    remove_category,
)
from ..domain.video.project_admin import add_project
from .locks import file_lock


class CatalogStore:
    def __init__(self, projects_file, library_dir) -> None:
        self._file = Path(projects_file) if projects_file else None
        self._library = Path(library_dir)
        self._lock = threading.Lock()

    def add_category(self, project: str, name: str,
                     note: str = "") -> tuple[ProjectCatalog, dict]:
        if self._file is None:
            raise CatalogWriteError("没有配置项目目录文件（config/projects.json），没法新建分类")

        with self._lock, file_lock(self._file):
            data = _read(self._file)
            updated, catalog = add_category(data, project, name, note)
            _write(self._file, updated)
            (self._library / project / name).mkdir(parents=True, exist_ok=True)
            return catalog, _created(catalog, project)

    def add_project(self, project: str, teacher: str = "", keywords=(),
                    template: str = "") -> ProjectCatalog:
        """加一个素材库项目，顺手把它（从模板抄来的）分类目录建出来。"""
        if self._file is None:
            raise CatalogWriteError("没有配置项目目录文件（config/projects.json），没法新建项目")

        with self._lock, file_lock(self._file):
            data = _read(self._file)
            updated, catalog = add_project(data, project, teacher, keywords, template)
            _write(self._file, updated)
            found = catalog.by_id(str(project).strip())
            root = self._library / (found.id if found else str(project).strip())
            # 不带模板时一个分类都没有：项目根目录也必须建出来，
            # 不然「新建项目」成功但本地看不到任何文件夹（用户 2026-11-28 反馈）。
            root.mkdir(parents=True, exist_ok=True)
            for name in (found.category_names if found else ()):
                (root / name).mkdir(parents=True, exist_ok=True)
            return catalog

    def remove_category(self, project: str, name: str) -> ProjectCatalog:
        """把分类从配置里删掉。分类目录里的素材由调用方先挪走（进回收站）。"""
        if self._file is None:
            raise CatalogWriteError("没有配置项目目录文件（config/projects.json），没法删分类")

        with self._lock, file_lock(self._file):
            data = _read(self._file)
            updated, catalog = remove_category(data, project, name)
            _write(self._file, updated)
            folder = self._library / project / name
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
            return catalog


def _created(catalog: ProjectCatalog, project_id: str) -> dict:
    """新分类刚追加到配置末尾，所以取最后一个就是它。

    short 字段保留给老前端/老调用方读，值就是分类名（不再有短名）。
    """
    found = catalog.by_id(project_id)
    name = found.category_names[-1]
    return {"name": name, "short": found.label_of(name),
            "note": found.note_of(name)}


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    return read_json(path)


def _write(path: Path, data: dict) -> None:
    write_json_atomic(path, data)
