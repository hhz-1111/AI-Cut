"""把本机素材库里"登记过的空镜素材"收成安装包预设，连同 AI 画像和清单。

为什么不在安装时直接把素材铺进 workspace\\library：Inno 的 onlyifdoesntexist 只看
文件名 —— 同一段素材换个文件名会被重复铺一份，同名不同内容又永远补不进去。
包里只放只读预设（presets\\library 按原相对路径 + 清单里的 size/sha256），装完之后
由后端按内容哈希播种：同项目已有相同内容跳过、重名加 (2)、绝不覆盖用户文件，
见 apps/server/infra/library_presets.py。

"登记过的空镜"= config/projects.json 里每个项目的分类（children 递归展开），
也就是 `library/<项目>/<分类路径>/<文件>` 这一层的文件。项目根下的源片、上传、
音乐库、_digital_human_src 都不收 —— 那是用户自己的东西，不该进安装包。

画像也要带：库里没有画像的素材进不了配镜（画像按内容哈希存，所以取子集就行）。

跑法：
    .venv\\Scripts\\python.exe scripts\\harvest_library_presets.py ^
        --library workspace\\library --projects config\\projects.json ^
        --profiles workspace\\materials_profile.json --out packaging\\cache\\presets
"""

import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path

MANIFEST = "manifest.json"
PROFILES = "materials_profile.json"
CHUNK = 1024 * 1024


def load_allowed(projects: Path) -> set[tuple[str, ...]]:
    """登记过的分类目录（相对 library 的路径元组）：项目 + 顶层分类 + children。"""
    data = json.loads(projects.read_text(encoding="utf-8"))
    allowed: set[tuple[str, ...]] = set()
    for project in data.get("projects") or []:
        prefix = (str(project["id"]),)
        allowed |= {prefix + path
                    for path in _category_paths(project.get("categories") or {})}
    return allowed


def _category_paths(categories: dict, prefix: tuple[str, ...] = ()) -> set[tuple[str, ...]]:
    paths: set[tuple[str, ...]] = set()
    for name, node in categories.items():
        here = prefix + (str(name),)
        paths.add(here)
        paths |= _category_paths((node or {}).get("children") or {}, here)
    return paths


def collect(library: Path, allowed: set[tuple[str, ...]]) -> list[Path]:
    """父目录正好是登记分类的文件才算空镜；别的位置（源片/上传/音乐库）一律跳过。"""
    return sorted(path for path in library.rglob("*")
                  if path.is_file() and path.relative_to(library).parts[:-1] in allowed)


def sha256_of(path: Path) -> str:
    """按块算，别整读进内存（单条素材能到几十 MB）。"""
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_items(library: Path, out: Path, files: list[Path]) -> list[dict]:
    """按原相对路径拷到 out/library，顺手把 size/sha256 记进清单。"""
    items = []
    for path in files:
        relative = path.relative_to(library)
        target = out / "library" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        items.append({"path": relative.as_posix(),
                      "size": path.stat().st_size,
                      "sha256": sha256_of(path)})
    return items


def load_profiles(path: Path) -> dict:
    """画像缓存是 {version, items}；也认扁平的 hash→画像，方便手工喂一份进来。"""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else None
    if isinstance(items, dict):
        return items
    return data if isinstance(data, dict) else {}


def pick_profiles(profiles: dict, items: list[dict]) -> dict:
    """只留收集到素材的画像；键就是 content_hash，和清单里的 sha256 对得上。"""
    return {item["sha256"]: profiles[item["sha256"]]
            for item in items if item["sha256"] in profiles}


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def harvest(library: Path, projects: Path, profiles: Path, out: Path) -> int:
    files = collect(library, load_allowed(projects))
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    items = copy_items(library, out, files)
    write_json(out / MANIFEST, {"version": time.strftime("%Y%m%d-%H%M%S"),
                                "items": items})
    picked = pick_profiles(load_profiles(profiles), items)
    write_json(out / PROFILES, picked)
    total_mb = sum(item["size"] for item in items) / (1024 * 1024)
    print(f"预设素材 {len(items)} 个，共 {total_mb:.1f} MB；带画像 {len(picked)} 条")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把登记过的空镜素材收成安装包预设")
    parser.add_argument("--library", type=Path, required=True, help="素材库根目录")
    parser.add_argument("--projects", type=Path, required=True,
                        help="projects.json（判断哪些目录算登记过的空镜）")
    parser.add_argument("--profiles", type=Path, required=True,
                        help="materials_profile.json（按内容哈希取画像子集）")
    parser.add_argument("--out", type=Path, required=True, help="预设输出目录（会先清空）")
    args = parser.parse_args(argv)
    return harvest(args.library, args.projects, args.profiles, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
