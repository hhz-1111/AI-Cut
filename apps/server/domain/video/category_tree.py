"""分类树：分类结构（含子分类）和分类路径的纯逻辑。

2026-11-08 加子分类后从 `project.py` 拆出来：那边还管项目识别、分类增删，
快到 400 行硬上限了（AGENTS §2.2）。这里只放"分类长什么样、路径怎么拆"：

  · `Category`：一个分类（可带一层子分类）
  · 路径：`利益点/腰腹`，`parent_of` / `split_path` 拆，`normalize_category_path` 校验
  · 配置解析：`category_from` / `children_from`

**对外 API 不变**：`project.py` import 并 re-export 这些符号，别的模块和测试仍然
`from .project import Category, parent_of` 就行。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    """一个空镜分类：目录名 + 画面细节说明（可以带子分类）。

    分类名和说明都是用户填的，**说明是 AI 读懂素材的锚点**（画面里几个人、
    什么身份、什么场景、在做什么），写得越具体 AI 判得越准。

    2026-11-07 用户拍板：**不再有"短名"**。界面（侧边栏/时间条/分镜表）一律显示分类名，
    分类名限制 10 个字以内。`short` 字段只保留读老配置用（进缓存指纹要稳定），
    新分类不再写它，`label` 也不再拿它当显示名。

    2026-11-08 起支持**子分类**（配置里写在 `children` 下，最多一层）：
    `Project.categories` 仍然只有顶层分类，子分类只挂在 `children` 里；
    素材库/配镜里用分类**路径**表示（`利益点/腰腹`）。子分类本轮只有名字、没有说明。
    """

    name: str
    note: str = ""
    short: str = ""
    children: tuple["Category", ...] = ()

    @property
    def label(self) -> str:
        """界面上显示的分类名。不再有短名，就是完整分类名（≤10 字）。"""
        return self.name

    @property
    def paths(self) -> tuple[str, ...]:
        """这棵子树里所有登记过的分类路径（先自己、再子分类，按配置顺序）。"""
        rows = [self.name]
        for child in self.children:
            rows.extend(f"{self.name}/{path}" for path in child.paths)
        return tuple(rows)


def split_path(path: str) -> tuple[str, ...]:
    """分类路径 → 段列表。`利益点/腰腹` → ("利益点", "腰腹")；空 → ()。

    每段去首尾空白（接口收进来的路径可能带空格），兼容反斜杠。
    配置里登记的名字不许带斜杠（见 `check_name`）。
    """
    return tuple(part.strip() for part in str(path or "").replace("\\", "/").split("/")
                  if part.strip())


def parent_of(path: str) -> str:
    """分类路径的第一段（父分类路径）。`利益点/腰腹` → `利益点`；顶层分类返回自己。"""
    parts = split_path(path)
    return parts[0] if parts else ""


def check_name(name: str, kind: str, error: type[ValueError] = ValueError) -> None:
    """项目名/分类名就是文件夹名，不能带路径分隔符，否则位置拆不开。"""
    if not name:
        raise error(f"{kind}名不能是空的")
    if "/" in name or "\\" in name:
        raise error(f"{kind}名「{name}」不能带斜杠 —— 它要当文件夹名用")


def normalize_category_path(path: str) -> str:
    """校验并规整一个分类路径：每段都不许带斜杠、不许 `.`/`..`。

    返回 `父/子` 形式；不合法时抛 ValueError（消息直接给人看）。
    上传/移动接口收分类路径前必须过这里 —— 分类名最终会拼成文件夹路径。
    """
    parts = split_path(path)
    if not parts:
        raise ValueError("分类不能为空")
    for part in parts:
        if part in (".", ".."):
            raise ValueError(f"分类路径里不能有「{part}」")
        check_name(part, "分类")
    return "/".join(parts)


def category_from(name: str, value) -> Category:
    """分类配置两种写法都认：老的字符串只写说明，对象写法带说明。

    对象写法可以带 `children`（子分类，本轮只有名字、没有说明）：
    `{"note": "...", "children": {"肩颈": {}, "腰腹": {}}}`。

    老配置里的 "short" 继续读进 Category.short：2026-11-07 起不再使用它，
    但读进来能让「项目配置指纹」对老片子保持不变，避免一次全量重分析。
    """
    category_name = str(name).strip()
    check_name(category_name, "分类")
    if isinstance(value, dict):
        return Category(name=category_name, note=str(value.get("note", "")),
                        short=str(value.get("short", "")),
                        children=children_from(value.get("children")))
    return Category(name=category_name, note=str(value or ""))


def children_from(value) -> tuple[Category, ...]:
    """读子分类。支持 {名字: 配置} 和 [名字, ...] 两种写法；没配就是空。"""
    if isinstance(value, dict):
        return tuple(category_from(name, item) for name, item in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(category_from(str(name), {}) for name in value)
    return ()
