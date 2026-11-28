"""把剪映效果包（%SerializedFormat%@ 容器）解成 JSON，方便逐项核对参数。

用法：
    .venv\\Scripts\\python.exe scripts\\huazi\\dump_effect_pack.py <包目录> [输出目录]

输出 <输出目录>/effect_prefab.json、main_scene.json（字段名来自 cccreator.dll 的字符串表）。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import amg_serialized as amg  # noqa: E402

DICT_BINARY = Path(r"D:\JianyingPro\11.6.0.14552\cccreator.dll")


def to_plain(value, names: dict[int, str]):
    """容器里的 (字段名, 值) 列表 → 字典；嵌套对象的字段 hash 也翻译成名字。"""
    if isinstance(value, list):
        if value and all(isinstance(item, tuple) and len(item) == 2 for item in value):
            out = {}
            for name, child in value:
                key = names.get(name, hex(name)) if isinstance(name, int) else str(name)
                out[str(key)] = to_plain(child, names)
            return out
        return [to_plain(item, names) for item in value]
    if isinstance(value, tuple):
        return [to_plain(item, names) for item in value]
    if isinstance(value, bytes):
        return value.hex()
    return value


def dump_container(path: Path, names: dict[int, str]) -> dict:
    records = amg.container(path.read_bytes())
    out = []
    for record in records:
        type_name, version, fields = amg.parse_record(record, names)
        out.append({"id": record["id"], "type": type_name, "version": version,
                    "fields": to_plain(fields, names)})
    return {"file": path.name, "records": out}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    pack = Path(argv[0])
    outdir = Path(argv[1]) if len(argv) > 1 else pack / "_dump"
    outdir.mkdir(parents=True, exist_ok=True)
    names = amg.build_dictionary(DICT_BINARY)
    if not names:
        print(f"名称表是空的：{DICT_BINARY} 不存在？")
        return 1
    print("名称表", len(names), "条")
    for name in ("effect.prefab", "main.scene"):
        source = pack / name
        if not source.is_file():
            continue
        target = outdir / (name.replace(".", "_") + ".json")
        data = dump_container(source, names)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print("写出", target, target.stat().st_size, "字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
