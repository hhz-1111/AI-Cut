"""项目：这条片子是哪门课，空镜该从哪个专属素材库里挑。

用户 2026-10-17 把素材库改成了「项目 / 分类 / 文件」两层，并明确：
**上传视频后先认出是哪个项目，再从那个项目的专属库里挑空镜**（不能串项目）。

识别优先用**位置**（源片放进项目文件夹时位置就是答案），其次**文案**（瑜伽/经络、普拉提），
最后用**认脸**兜底（文案方向说得模糊时，是谁的课就用谁的素材）。
这三条的顺序和权重都是实测经验：位置最硬，文案比认脸稳（口播段里老师经常不在画面）。

这里只有纯逻辑：读什么路径、文案里出现什么词，不碰文件也不调模型。
"""

import copy
from dataclasses import dataclass

from .category_tree import (
    Category,
    category_from as _category_from,
    check_name as _check_name,
    normalize_category_path,
    parent_of,
    split_path as _split_path,
)

# 三种证据的强度。位置是用户自己放的，最可信；文案次之；认脸只是兜底。
LOCATION_SCORE = 100
KEYWORD_SCORE = 10
FACE_SCORE = 5

#: 分类名字数上限（2026-11-07 用户要求）：侧边栏只有 236px，10 个字能完整显示。
CATEGORY_NAME_MAX_CHARS = 10


@dataclass(frozen=True)
class Project:
    """一个项目（一门课）。老师、关键词、专属分类都绑在这里。

    teachers 是列表：将来一个项目有多个老师（比如品牌课换了主讲）时直接加名字；
    teacher 留着是给界面和日志显示用的第一个。
    """

    id: str
    teacher: str = ""
    teachers: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    teacher_categories: tuple[str, ...] = ()
    categories: tuple[Category, ...] = ()

    @property
    def teacher_names(self) -> tuple[str, ...]:
        return self.teachers or ((self.teacher,) if self.teacher else ())

    @property
    def category_names(self) -> tuple[str, ...]:
        """顶层分类名（配镜推荐/模板复制只认这一层，子分类不进推荐）。"""
        return tuple(item.name for item in self.categories)

    @property
    def category_paths(self) -> tuple[str, ...]:
        """所有登记过的分类路径（顶层 + 子分类），按配置顺序。"""
        return tuple(path for item in self.categories for path in item.paths)

    def find_category(self, path: str) -> Category | None:
        """按分类路径找配置项：`利益点` / `利益点/腰腹`；没登记返回 None。"""
        parts = _split_path(path)
        if not parts:
            return None
        rows = self.categories
        found: Category | None = None
        for name in parts:
            found = next((item for item in rows if item.name == name), None)
            if found is None:
                return None
            rows = found.children
        return found

    def is_category(self, path: str) -> bool:
        return self.find_category(path) is not None

    def note_of(self, path: str) -> str:
        found = self.find_category(path)
        return found.note if found is not None else ""

    def is_teacher_category(self, path: str) -> bool:
        """这个分类（含子分类）的画面里有没有老师本人出镜。

        **按父级判**：teacher_categories 里登记的是顶层分类；子分类继承父级的身份。
        显式登记在 teacher_categories 里的优先；用户在分类名/说明里写了"老师"的也算。
        素人/学员分类不算 —— 身份判定完全由分类决定，不靠 AI 猜。
        """
        parent = parent_of(path)
        if not parent:
            return False
        if parent in self.teacher_categories:
            return True
        text = f"{parent} {self.note_of(parent)}"
        if "助教" in text:
            return False
        return ("老师" in text and "素人" not in text
                and "学员" not in self.label_of(path))

    def label_of(self, path: str) -> str:
        """界面上显示的分类名 = 路径最后一段（子分类显示叶子名，≤10 字）。"""
        parts = _split_path(path)
        return parts[-1] if parts else ""

    def category_scope(self, path: str) -> tuple[str, ...]:
        """配镜可用集合：父路径 + 该父下全部子路径（父放第一）；未登记返回 ()。

        **P5 配镜的唯一入口**：原片标到哪个大类，候选池就是这一整套。
        正常输入是顶层分类；传子分类时返回的也是它那一整棵（配镜范围由父级定）。
        配置没有 children 时恒等返回 `(父,)`，行为和现在完全一样。
        """
        parent = parent_of(path)
        found = self.find_category(parent) if parent else None
        return found.paths if found is not None else ()

    def canonical_category(self, path: str) -> str:
        """路径 → 配置认可的写法：登记过就原样；否则最近的已登记父级；都没有 ""。

        兼容策略：库里已经存在的**未登记子目录**按父分类处理（素材不丢），
        等配置补上 children 再自动变成独立子类。
        """
        parts = _split_path(path)
        if not parts:
            return ""
        for end in range(len(parts), 0, -1):
            candidate = "/".join(parts[:end])
            if self.find_category(candidate) is not None:
                return candidate
        return ""


@dataclass(frozen=True)
class ProjectCatalog:
    """全部项目。配置外置在 config/projects.json，领域层只认这份结构。"""

    projects: tuple[Project, ...] = ()

    @classmethod
    def from_dict(cls, data: dict) -> "ProjectCatalog":
        projects: list[Project] = []
        seen: set[str] = set()
        for item in (data or {}).get("projects") or []:
            project = _project_from(item)
            if project.id in seen:
                raise ValueError(f"项目 id 重复了：「{project.id}」")
            seen.add(project.id)
            projects.append(project)
        return cls(projects=tuple(projects))

    def by_id(self, project_id: str) -> Project | None:
        for project in self.projects:
            if project.id == project_id:
                return project
        return None

    def by_teacher(self, teacher: str) -> Project | None:
        for project in self.projects:
            if teacher and teacher in project.teacher_names:
                return project
        return None

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(project.id for project in self.projects)


@dataclass(frozen=True)
class ProjectGuess:
    """认出项目的结果。evidence 留给人看（"凭什么是这个项目"）。"""

    project_id: str = ""
    evidence: str = ""
    score: int = 0

    @property
    def found(self) -> bool:
        return bool(self.project_id)

    def to_dict(self) -> dict:
        return {"project_id": self.project_id, "evidence": self.evidence, "score": self.score}


def detect_project(script_text: str, catalog: ProjectCatalog, *,
                   face_person: str = "", source_project: str = "") -> ProjectGuess:
    """先定位项目。位置 > 文案 > 认脸；都认不出就返回空，由调用方停下来问人。

    source_project 是"源片放在哪个项目文件夹里"——用户现在就是这么整理的，
    所以它一旦对得上就直接定案，不再猜。
    """
    if source_project and catalog.by_id(source_project):
        return ProjectGuess(source_project, f"源片放在「{source_project}」项目文件夹里",
                            LOCATION_SCORE)

    best = _by_keyword(script_text, catalog)
    if best is not None:
        return best

    if face_person:
        project = catalog.by_teacher(face_person)
        if project is not None:
            return ProjectGuess(project.id, f"文案没提方向，但认脸认出是{face_person}",
                                FACE_SCORE)
    return ProjectGuess()


def location_of(relative: str) -> tuple[str, str]:
    """把素材在库里的相对路径拆成（项目，分类路径）。

    `瑜伽/利益点/a.mp4`        → ("瑜伽", "利益点")
    `瑜伽/利益点/腰腹/a.mp4`   → ("瑜伽", "利益点/腰腹")   ← 子分类，用 `/` 拼路径
    `瑜伽/源片/a.mp4`          → ("瑜伽", "源片")          ← 分类不认识，调用方按源片处理
    `sample_v01.mp4`           → ("", "")                  ← 库根，老素材/源片都在这
    """
    parts = [part for part in str(relative).replace("\\", "/").split("/") if part]
    if len(parts) <= 1:
        return ("", "")
    return (parts[0], "/".join(parts[1:-1]))


def is_material(project: str, category: str, catalog: ProjectCatalog) -> bool:
    """这个位置上的文件能不能当空镜素材：项目和分类都必须在配置里登记过。

    用户要求源片和空镜分开：源片放项目文件夹根下（或自己建一个别的目录），
    只要不是登记过的空镜分类，就不参与配镜。

    子目录兼容：**未登记的子目录按父分类处理**（`利益点/没登记的子类` 仍算空镜，
    归属父分类），不会因为目录多了一层就让素材凭空消失；父级也没登记才算源片。
    """
    found = catalog.by_id(project)
    if not found or not category:
        return False
    return bool(found.canonical_category(category))


class CatalogWriteError(ValueError):
    """分类写不进配置：项目不存在、重名、名字不合法、思路不在词表。"""


def add_category(data: dict, project_id: str, name: str,
                 note: str = "") -> tuple[dict, ProjectCatalog]:
    """往项目目录里加一个空镜分类，返回新配置和重新解析的目录。

    只改内存里的 dict，落盘由 infra 负责（domain 不碰文件）。
    配置里原来的写法（字符串分类、version 字段、其它项目）原样保留。
    **画面细节说明必填** —— 它就是 AI 读懂素材的提示词，空着等于让 AI 瞎猜。
    分类名**最多 10 个字**（2026-11-07 用户要求，侧边栏要能完整显示）；
    不再写"短名"。
    """
    catalog = ProjectCatalog.from_dict(data)
    project = catalog.by_id(project_id)
    if project is None:
        raise CatalogWriteError(f"没有「{project_id}」这个项目")
    name = str(name).strip()
    _check_name(name, "分类", CatalogWriteError)
    if len(name) > CATEGORY_NAME_MAX_CHARS:
        raise CatalogWriteError(
            f"分类名最多 {CATEGORY_NAME_MAX_CHARS} 个字（「{name}」有 {len(name)} 个）")
    if project.is_category(name):
        raise CatalogWriteError(f"「{project_id}」下已经有「{name}」这个分类了")
    note = str(note).strip()
    if not note:
        raise CatalogWriteError(
            "画面细节说明不能为空：AI 靠它理解这段画面（几个人、什么身份、什么场景、在做什么）")

    updated = copy.deepcopy(data or {})
    row = next(item for item in updated["projects"]
               if str(item["id"]).strip() == project_id)
    row.setdefault("categories", {})
    row["categories"][name] = {"note": note}
    return updated, ProjectCatalog.from_dict(updated)


def remove_category(data: dict, project_id: str, category_path: str) -> tuple[dict, ProjectCatalog]:
    """从项目里删掉一个空镜分类（可以是父分类路径，删父=连子分类一起删）。

    **只改配置，不碰文件**：分类（含子分类）里的素材由上层先挪进回收站（能救回来），
    这里只负责把分类从名单里拿掉。也顺手把它从 teacher_categories 里摘掉。

    删父分类时，配置里的 `children` 跟着整棵一起消失 —— 上层需要先按
    `category_scope` 把子树素材都收进回收站（见 api/library_ops.delete_category）。
    """
    catalog = ProjectCatalog.from_dict(data)
    project = catalog.by_id(project_id)
    if project is None:
        raise CatalogWriteError(f"没有「{project_id}」这个项目")
    parts = _split_path(category_path)
    if not parts:
        raise CatalogWriteError("分类不能为空")
    name = "/".join(parts)
    if not project.is_category(name):
        raise CatalogWriteError(f"「{project_id}」下没有「{name}」这个分类")
    if len(parts) > 2:
        raise CatalogWriteError(f"分类路径最多两层：「{name}」太深了")

    updated = copy.deepcopy(data or {})
    row = next(item for item in updated["projects"]
               if str(item["id"]).strip() == project_id)
    categories = row.get("categories") or {}
    if len(parts) == 1:
        categories.pop(parts[0], None)
        teachers = row.get("teacher_categories")
        if isinstance(teachers, list) and parts[0] in teachers:
            teachers.remove(parts[0])
    else:
        parent = categories.get(parts[0])
        children = parent.get("children") if isinstance(parent, dict) else None
        if isinstance(children, dict):
            children.pop(parts[1], None)
            if not children:
                parent.pop("children", None)
    return updated, ProjectCatalog.from_dict(updated)


def _by_keyword(script_text: str, catalog: ProjectCatalog) -> ProjectGuess | None:
    """文案关键词认项目：项目关键词 + 老师名字都算。

    老师名字要算：口播里经常只说「我是示例老师乙/示例老师甲」、不提「瑜伽/普拉提」；
    以前只认项目关键词，这类片子会认不出、弹旧提示（2026-11-18 用户反馈）。
    """
    text = str(script_text or "")
    scored = [(sum(text.count(word) for word in _match_words(project) if word), project)
              for project in catalog.projects]

    hits = [(count, project) for count, project in scored if count]
    if not hits:
        return None
    count, project = max(hits, key=lambda row: row[0])
    words = "、".join(word for word in _match_words(project) if word in text)
    return ProjectGuess(project.id, f"文案里提到「{words}」", KEYWORD_SCORE + count)


def _match_words(project: Project) -> tuple[str, ...]:
    """文案里能认出项目的词：配置的关键词 + 老师名字（去重、保持顺序）。"""
    return tuple(dict.fromkeys((*project.keywords, *project.teacher_names)))


def _project_from(data: dict) -> Project:
    categories = data.get("categories") or {}
    project_id = str(data["id"]).strip()
    _check_name(project_id, "项目")
    teacher = str(data.get("teacher", ""))
    teachers = tuple(str(name) for name in data.get("teachers") or ([teacher] if teacher else []))
    return Project(
        id=project_id,
        teacher=teacher or (teachers[0] if teachers else ""),
        teachers=teachers,
        keywords=tuple(str(word) for word in data.get("keywords") or []),
        teacher_categories=tuple(str(name) for name in data.get("teacher_categories") or []),
        categories=tuple(_category_from(name, value) for name, value in categories.items()),
    )
