"""把源片里"什么文案配什么空镜"一条条扒出来，攒成配镜的标准答案库。

**为什么要**：源片的**后贴口播本来就是按规范配好空镜的** —— 那些镜头就是标准答案。
光拿文案去猜（或者硬编码几条关键词）不叫理解；正确的做法是**从规范里学**：
把"这段话 ↔ 这个画面"的对照攒起来，配镜时拿最像的几条当例子给模型看。
素材库再大也不怕 —— 新素材只要描述出"画面在演什么"，就能跟这些标准答案对上。

只用现成数据（镜头 + 分类 + 分界点 + 字幕），**不花一分钱 API**。

跑法：.venv\\Scripts\\python.exe scripts\\learn_broll_pairs.py
输出：workspace/broll_pairs.json（给程序用）+ docs/BROLL_PLAYBOOK.md（给人看）
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.video.script_reader import load_scripts  # noqa: E402

WORKSPACE = ROOT / "workspace"
PAIRS = WORKSPACE / "broll_pairs.json"
DOC = ROOT / "docs" / "BROLL_PLAYBOOK.md"


def loaded(name: str) -> dict:
    return json.loads((WORKSPACE / name).read_text(encoding="utf-8"))


def pairs_of(name: str, info: dict, shots: dict, classes: dict,
             scripts: dict) -> list[dict]:
    """一条片子里每个**原片空镜镜头**配的是哪段文案。

    只取非"讲话"的镜头：讲话镜头是老师在镜头前说，原片本来就没配空镜。
    """
    cached = shots[name]
    labels = classes[name]
    script = scripts[info["asset_id"]]

    rows: list[dict] = []
    for index, shot in enumerate(cached):
        label = labels.get(str(index), {})
        if label.get("kind") == "讲话":
            continue

        start, end = int(shot["start_frame"]), int(shot["end_frame"])
        rows.append({
            "asset_id": info["asset_id"],
            "name": name,
            "start_frame": start,
            "end_frame": end,
            "seconds": round((end - start) / 30, 2),
            "text": script.text_between(start, end).strip(),
            "scene": str(label.get("scene", "")).strip(),
        })
    return rows


def main() -> int:
    shots = loaded("shots.json")
    classes = loaded("shot_classes.json")
    scripts = load_scripts(WORKSPACE / "video_scripts.json")
    samples = loaded("samples.json")["samples"]
    by_name = {item["id"]: item for item in samples}

    all_rows: list[dict] = []
    for name in sorted(shots):
        all_rows += pairs_of(name, by_name[name], shots, classes, scripts)

    PAIRS.write_text(json.dumps(all_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    DOC.write_text(render_doc(all_rows), encoding="utf-8")
    print(f"标准答案 {len(all_rows)} 条 → {PAIRS.relative_to(ROOT)}")
    print(f"人看的表 → {DOC.relative_to(ROOT)}")
    return 0


def render_doc(rows: list[dict]) -> str:
    """给人看的对照表：每条先写"这段话在说什么"，再写"原片配的是什么画面"。"""
    lines = [
        "# 空镜配镜 · 标准答案库",
        "",
        "> **这是从源片里扒出来的规范，不是我编的。**",
        "> 源片的**后贴口播本来就按规范配好了空镜**，每个空镜镜头配的是哪段话，",
        "> 一条条列在下面。配镜时拿最像的几条当例子给模型看（见 `scripts/learn_broll_pairs.py`）。",
        ">",
        f"> 共 {len(rows)} 条，来自 {len({row['name'] for row in rows})} 条片子。",
        "> 重新生成：`.venv\\Scripts\\python.exe scripts\\learn_broll_pairs.py`",
        "",
    ]
    for name in sorted({row["name"] for row in rows}):
        group = [row for row in rows if row["name"] == name]
        total = sum(row["seconds"] for row in group)
        lines += [f"## {name}（{len(group)} 个空镜，共 {total:.1f} 秒）", "",
                  "| 时间 | 时长 | 这段话在说什么 | 原片配的画面 |", "| --- | --- | --- | --- |"]
        for row in group:
            text = row["text"].replace("|", "／") or "（这段没读到字幕）"
            scene = row["scene"].replace("|", "／") or "（没描述）"
            lines.append(f"| {row['start_frame'] / 30:.1f}s | {row['seconds']}s | "
                         f"{text} | {scene} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
