"""开发调试垃圾的识别与清理（只认 workspace/cache 顶层目录）。

`cache/` 下混着产品缓存和调参留下的目录。规则是**白名单排除**：
  · 产品缓存 `PRODUCT_CACHES`（huazi/effect/preview_proxy/style_probe）永不删；
  · 其余顶层目录全部当候选垃圾，报告里分类——已知调参前缀（`huazi_bake*`、
    `probe*`、`thumb_probe`、其它 `huazi_*`）标"调参残留"，认不出的标"未知"，
    未知的也要人确认。
  · `style_probe` 名字像调试目录，其实是产品量测缓存（`infra/subtitle/measure_cache.py`），
    只在 `review_units` 里报告"别动"，永不参与删除。

删之前还要过 `code_reference_hits`：如果在 `apps/` + `scripts/` 里某个目录名被当成
缓存路径写死，说明可能有代码依赖，拒绝删（`HuaziBaker` 这类类名/模块名不算，见实现）。

以后新增产品缓存目录，必须把它加进 PRODUCT_CACHES，否则会被当成垃圾候选列出来
（测试会锁住 PRODUCT_CACHES 和预算白名单/产品提示清单一致）。
"""

import os
import re
from pathlib import Path

from .cache_fs import RemoveResult, TrimUnit, cache_dir, check_unit, is_link, measure, remove_unit

#: 前缀匹配的调试目录名（精确前缀）。
DEV_JUNK_PREFIXES = ("huazi_bake", "probe")
#: 整名匹配的调试目录名。
DEV_JUNK_EXACT = ("thumb_probe",)

#: 名字像调试目录、实际是产品缓存的：只报告，永不删（style_probe = 字幕样式量测结果）。
REVIEW_CACHES = ("style_probe",)

#: cache 顶层的产品缓存目录：永不删，也不进开发垃圾候选。
#: 和 cache_budget.BUDGET_CACHES + REVIEW_CACHES 必须一致（测试锁住），新增产品缓存别漏。
PRODUCT_CACHES = ("huazi", "effect", "preview_proxy", "style_probe")

#: 已知调参残留的前缀/整名；只用于报告分类，不再决定"是不是候选"。
DEV_JUNK_PREFIXES = ("huazi_bake", "probe")
DEV_JUNK_EXACT = ("thumb_probe",)

#: 代码引用检查扫哪些目录/后缀；node_modules、dist 这类不扫。
SOURCE_DIRS = ("apps", "scripts")
SOURCE_SUFFIXES = (".py", ".ps1", ".mjs", ".ts", ".js")
SOURCE_SKIP_DIRS = {"node_modules", "dist", "build", "__pycache__", ".venv", ".git"}
#: 回收工具自己会提到这些名字（模式定义/文档），不算"代码在用这个缓存目录"。
SOURCE_IGNORE_FILES = {
    "apps/server/infra/project/cache_junk.py",
    "apps/server/infra/project/cache_budget.py",
    "apps/server/infra/project/cache_tiers.py",
    "apps/server/infra/project/cache_gc.py",
    "scripts/prune_caches.py",
}
#: 只有"路径形态"才算引用：`cache/名字` 或 `"cache" / "名字"`。
#: 单独一个 `"probe"` 是 dict key / 文件名前缀（如 probe.hook），不是缓存目录。
_REFERENCE_PATTERNS = (
    r"cache[/\\]{name}(?![\w])",
    r"[\"']cache[\"']\s*/\s*[\"']{name}[\"']",
)


def dev_junk_units(workspace) -> list[TrimUnit]:
    """列出 cache 顶层除去产品白名单之外的所有目录（只是候选，不删）。"""
    root = cache_dir(workspace)
    if not root.is_dir():
        return []
    units: list[TrimUnit] = []
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if entry.name.startswith(".") or is_link(entry) or not entry.is_dir():
            continue
        if entry.name in PRODUCT_CACHES:
            continue
        size, mtime = measure(entry)
        units.append(TrimUnit(entry, size, mtime, 0, "dir"))
    return units


def dev_junk_category(name: str) -> str:
    """报告分类：空串 = 产品缓存；"调参残留" = 认得出的调试目录；"未知" = 要人确认的。"""
    if name in PRODUCT_CACHES:
        return ""
    if name in DEV_JUNK_EXACT or any(name.startswith(prefix) for prefix in DEV_JUNK_PREFIXES):
        return "调参残留"
    if name.startswith("huazi_"):
        return "调参残留"
    return "未知"


def review_units(workspace) -> list[TrimUnit]:
    """产品缓存里名字像调试目录的（style_probe）：只给报告标注，永不参与删除。"""
    root = cache_dir(workspace)
    if not root.is_dir():
        return []
    units: list[TrimUnit] = []
    for name in REVIEW_CACHES:
        target = root / name
        if target.is_dir() and not is_link(target):
            size, mtime = measure(target)
            units.append(TrimUnit(target, size, mtime, 0, "dir"))
    return units


def remove_dev_junk(workspace, protect=()) -> RemoveResult:
    """真删开发垃圾；`protect` 里的目录名跳过（代码引用检查没过的）。"""
    root = cache_dir(workspace)
    blocked = {str(name) for name in protect}
    removed: list[TrimUnit] = []
    skipped: list[tuple[TrimUnit, str]] = []
    for unit in dev_junk_units(workspace):
        reason = _check_dev_unit(root, unit.path, blocked)
        if reason:
            skipped.append((unit, reason))
            continue
        try:
            remove_unit(unit)
        except OSError as exc:
            skipped.append((unit, f"删不掉：{exc}"))
            continue
        removed.append(unit)
    return RemoveResult(removed=removed, skipped=skipped)


def code_reference_hits(repo_root, names) -> dict[str, list[str]]:
    """在 apps/ + scripts/ 里找"把目录名当缓存路径写死"的证据（名字 → 文件:行号）。

    只认路径形态（`cache/<名字>` 或 `"cache" / "<名字>"`）：单独一个 `"probe"` 是
    dict key、`from .huazi_bake import ...` 是模块名——代码不是数据，别混淆。
    回收工具自己的文件不参与检查（它们只是描述这些模式）。
    """
    patterns = {name: re.compile("|".join(pattern.format(name=re.escape(name))
                                           for pattern in _REFERENCE_PATTERNS),
                                 re.IGNORECASE)
                for name in names}
    hits: dict[str, list[str]] = {name: [] for name in names}
    for path in _source_files(Path(repo_root)):
        relative = _rel(repo_root, path).replace("\\", "/")
        if relative in SOURCE_IGNORE_FILES:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for name, pattern in patterns.items():
            for number, line in enumerate(lines, 1):
                if pattern.search(line):
                    hits[name].append(f"{relative}:{number}")
                    break
    return hits


def _check_dev_unit(root: Path, target: Path, blocked: set[str]) -> str:
    if target.name in blocked:
        return "apps/scripts 里还有代码把这个目录名当缓存路径用（拒绝删）"
    if target.name in PRODUCT_CACHES:
        return "是产品缓存，拒绝删"
    if not target.is_dir():
        return "不在开发垃圾候选里（只清目录）"
    try:
        parent = target.parent.resolve()
    except OSError as exc:
        return f"解析路径失败：{exc}"
    if parent != root.resolve():
        return "不在 cache 顶层"
    return check_unit(root, target)


def _source_files(repo_root: Path):
    for folder_name in SOURCE_DIRS:
        folder = repo_root / folder_name
        if not folder.is_dir():
            continue
        for root, dirs, files in os.walk(folder):
            dirs[:] = [name for name in dirs if name not in SOURCE_SKIP_DIRS]
            for name in files:
                if Path(name).suffix.lower() in SOURCE_SUFFIXES:
                    yield Path(root) / name


def _rel(repo_root, path: Path) -> str:
    try:
        return str(Path(path).relative_to(Path(repo_root)))
    except ValueError:
        return str(path)
