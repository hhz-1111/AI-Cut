"""扫本机剪映草稿：看用户实际用过哪些文字动画 / 花字 / 画面特效。

只读：解密结果只在内存里，不写回草稿目录。输出 UTF-8 文本。
用法：
    .venv\\Scripts\\python.exe scripts\\scan_jianying_looks.py
"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps"))

from server.infra.jianying import decrypt_draft, find_install_dir  # noqa: E402

DRAFT_ROOT = Path(r"D:\JianyingPro Drafts")


def _us(anim: dict) -> float:
    """剪映时间单位是微秒。"""
    return float(anim.get("duration") or 0) / 1_000_000


def main() -> int:
    install = find_install_dir()
    drafts = sorted(p for p in DRAFT_ROOT.iterdir() if p.is_dir())
    anims: Counter[tuple[str, str]] = Counter()
    durations: dict[tuple[str, str], list[float]] = {}
    text_fx: Counter[str] = Counter()
    video_fx: Counter[tuple[str, str]] = Counter()
    text_total = 0
    text_animated = 0
    scanned = 0

    for folder in drafts:
        content = folder / "draft_content.json"
        if not content.is_file():
            continue
        try:
            draft = decrypt_draft(content, install)
        except Exception as exc:  # noqa: BLE001 - 单份读不动就跳过
            print(f"[跳过] {folder.name}: {exc}")
            continue
        scanned += 1
        materials = draft.get("materials") or {}
        anim_ids = {
            str(item.get("id"))
            for item in materials.get("material_animations") or []
        }
        for item in materials.get("material_animations") or []:
            for anim in item.get("animations") or []:
                key = (str(anim.get("type") or "?"), str(anim.get("name") or "?"))
                anims[key] += 1
                durations.setdefault(key, []).append(_us(anim))

        texts = materials.get("texts") or []
        text_total += len(texts)
        for text in texts:
            refs = {str(ref) for ref in text.get("extra_material_refs") or []}
            if refs & anim_ids:
                text_animated += 1

        for item in materials.get("effects") or []:
            if str(item.get("type")) != "text_effect":
                continue
            name = str(item.get("name") or "?")
            panel = str(item.get("category_name") or item.get("category_id") or "?")
            text_fx[f"{name}｜{panel}｜{item.get('resource_id') or item.get('effect_id')}"] += 1

        for item in materials.get("video_effects") or []:
            name = str(item.get("name") or "?")
            params = ",".join(
                f"{p.get('name')}={p.get('value')}"
                for p in item.get("adjust_params") or []
            )
            video_fx[f"{name}｜{params}"] += 1

    print(f"草稿 {scanned}/{len(drafts)} 份；文字素材 {text_total} 条，其中带动画 {text_animated} 条\n")
    print("== 文字动画 ==")
    for (kind, name), count in anims.most_common():
        ds = durations.get((kind, name)) or []
        span = f"{min(ds):.2f}~{max(ds):.2f}s" if ds else "?"
        print(f"{count:4d}  {kind:5s}  {name}  时长 {span}")
    print("\n== 花字（text_effect）==")
    for key, count in text_fx.most_common(30):
        print(f"{count:4d}  {key}")
    print("\n== 画面特效 ==")
    for key, count in video_fx.most_common(30):
        print(f"{count:4d}  {key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
