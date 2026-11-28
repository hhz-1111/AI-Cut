"""检查「配置里的项目」和「库里的文件夹」对不对得上 —— 加新项目时的纯逻辑。

和 `project.py` 分开，是因为那边管"怎么认项目/怎么取素材"，这边管"配置有没有漏"。
读盘在 `scripts/check_projects.py`，这里只收"库里每个文件的（项目，分类）"。
"""

from dataclasses import dataclass

from .project import Project, ProjectCatalog


@dataclass(frozen=True)
class ProjectIssue:
    """检查出来的一条问题。level = "error"（库里的文件被浪费了）或 "warn"（还没配齐）。"""

    level: str
    message: str


def audit_projects(locations: list[tuple[str, str]],
                   catalog: ProjectCatalog) -> list[ProjectIssue]:
    """检查"配置的项目"和"库里的文件夹"对不对得上，给加新项目的人看。

    **error 只给"文件被白放了"的情况**（整个项目/分类没登记）；
    项目还没建文件夹、分类还没放素材，都只是 warn —— 未来项目可以先占位。
    """
    configured = {project.id: project for project in catalog.projects}
    seen_projects, seen_categories = _seen(locations)

    issues: list[ProjectIssue] = []
    for project in catalog.projects:
        issues += _audit_configured(project, seen_projects, seen_categories)
    for name in sorted(seen_projects - set(configured)):
        issues.append(ProjectIssue("error", f"库里有「{name}」文件夹，但 "
                                            f"config/projects.json 里没登记 —— "
                                            f"里面的文件会被当成源片，配不了空镜"))
    for name in sorted(seen_projects & set(configured)):
        issues += _audit_categories(configured[name], seen_categories.get(name, set()))
    issues += _audit_conflicts(catalog)
    return issues


def _audit_categories(project: Project, seen: set[str]) -> list[ProjectIssue]:
    """库里的每个子目录都要能落到一个已登记的分类上。

    2026-11-08 起支持子分类：未登记的子目录会**按最近已登记的父分类使用**（不丢素材），
    所以它只是 warn；整个分类都没登记才是 error。
    """
    issues: list[ProjectIssue] = []
    for category in sorted(seen):
        canonical = project.canonical_category(category)
        if canonical == category:
            continue
        if canonical:
            issues.append(ProjectIssue(
                "warn", f"「{project.id}」下的子目录「{category}」还没登记，"
                        f"先按父分类「{canonical}」使用"))
        else:
            issues.append(ProjectIssue(
                "error", f"「{project.id}」下有个没登记的分类「{category}」—— "
                         f"不会被当空镜；要它参与配镜，在 config/projects.json 里加一行"))
    return issues


def _seen(locations: list[tuple[str, str]]) -> tuple[set[str], dict[str, set[str]]]:
    seen_projects: set[str] = set()
    seen_categories: dict[str, set[str]] = {}
    for project, category in locations:
        if not project:
            continue
        seen_projects.add(project)
        if category:
            seen_categories.setdefault(project, set()).add(category)
    return seen_projects, seen_categories


def _audit_conflicts(catalog: ProjectCatalog) -> list[ProjectIssue]:
    """关键词/老师跨项目重复时，认项目会含糊 —— 新项目不要和别人抢同一个词。"""
    issues: list[ProjectIssue] = []
    keyword_owners: dict[str, list[str]] = {}
    teacher_owners: dict[str, list[str]] = {}
    for project in catalog.projects:
        for word in project.keywords:
            keyword_owners.setdefault(word, []).append(project.id)
        for teacher in project.teacher_names:
            teacher_owners.setdefault(teacher, []).append(project.id)

    for word, owners in sorted(keyword_owners.items()):
        if len(owners) > 1:
            issues.append(ProjectIssue("warn", f"关键词「{word}」同时配给了{'、'.join(owners)} "
                                               f"—— 文案里出现时可能认到别的项目"))
    for teacher, owners in sorted(teacher_owners.items()):
        if len(owners) > 1:
            issues.append(ProjectIssue("warn", f"老师「{teacher}」同时出现在{'、'.join(owners)} "
                                               f"项目 —— 文案没提方向时认脸不知道归哪个"))
    return issues


def _category_has_files(seen: set[str], name: str) -> bool:
    """这个分类（或它的子分类）下面有没有素材文件。"""
    return any(item == name or item.startswith(name + "/") for item in seen)


def _audit_configured(project: Project, seen_projects: set[str],
                      seen_categories: dict[str, set[str]]) -> list[ProjectIssue]:
    issues: list[ProjectIssue] = []
    if project.id not in seen_projects:
        issues.append(ProjectIssue("warn", f"配置了「{project.id}」，但库里还没有这个项目"
                                           f"文件夹（先占位也可以，等素材来了直接放进去）"))
    else:
        for category in project.categories:
            if not _category_has_files(seen_categories.get(project.id, set()), category.name):
                issues.append(ProjectIssue("warn", f"「{project.id} / {category.name}」配了，"
                                                   f"但文件夹里还没有文件"))
        if not seen_categories.get(project.id):
            issues.append(ProjectIssue("warn", f"「{project.id}」还没有可用空镜素材"
                                               f"（只能当源片，配不了镜）"))
    if not project.keywords:
        issues.append(ProjectIssue("warn", f"「{project.id}」没配 keywords —— "
                                           f"文案里认不出方向，只能靠位置/认脸"))
    if project.teacher_names and not project.teacher_categories:
        issues.append(ProjectIssue("warn", f"「{project.id}」没配 teacher_categories —— "
                                           f"文案没提方向时认脸兜底用不了"))
    return issues
