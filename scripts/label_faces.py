"""给素材和片子打上"画面里的人是谁"。

为什么要：素材里有两位老师 —— 示例老师乙（瑜伽）、示例老师甲（普拉提）。
给一条普拉提的片子配空镜，配进瑜伽老师示例老师乙的画面，就是用户说的"混用"。

**参考脸从哪来**（已知的两个人）：
  · `女老师动作` 里的素材 = 示例老师乙（瑜伽老师）
  · `男老师动作` 里的素材 = 示例老师甲（普拉提老师）

跑法：
    .venv\\Scripts\\python.exe scripts\\label_faces.py            # 打标签，写 workspace/faces.json
    .venv\\Scripts\\python.exe scripts\\label_faces.py --check    # 只验参考脸分不分得开

源片只量**口播段**：前贴里是演员，拿他们的脸当"这条片子的老师"就错了。
"""

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import LocalLibrary  # noqa: E402
from server.infra.video.plan_cache import file_hash  # noqa: E402
from server.infra.video.faces import (  # noqa: E402
    CONFIDENT,
    MIN_FACE_AREA,
    biggest_face_of,
    similarity,
    who_is,
)

WORKSPACE = ROOT / "workspace"
MODELS = WORKSPACE / "models"
OUTPUT = WORKSPACE / "faces.json"

# 素材库的人物约定（**用户 2026-10-17 改成按项目分类**）：
#   · 项目配置里的 `teacher_categories`（示例老师甲老师动作 / 示例老师乙老师动作…）里是两位老师
#   · **其他分类里全是素人**（利益点/痛点/对着手机练习/助教老师/跑步 跳广场舞…）
#
# 所以素材的人物**只看分类目录**，不在别的目录里靠分数猜。
# 猜错的代价是实打实的：实测痛点里有条中年女演员像示例老师乙 0.40~0.42
#（真示例老师乙的素材是 0.45~0.95）—— 一旦把她当成示例老师乙，这条好素材就被挡在
# 示例老师甲的片子外面了。素人本来两条片子都能用，没必要冒这个险。
#
# 认人的分数门槛只在**源片**上用：源片要知道是哪位老师的课。
# 定在 0.55（见 infra/video/faces.py 里的 CONFIDENT）：
# 真老师实拍 0.45~0.95，而素人最高只摸到 0.42。


def category_people(config: AppConfig) -> dict[str, str]:
    """分类目录 → 老师。分类名来自 config/projects.json，不在代码里写死。"""
    return {category: project.teacher
            for project in config.projects.projects
            for category in project.teacher_categories}


def references(library: LocalLibrary, people: dict[str, str]) -> dict[str, np.ndarray]:
    """两位老师的参考特征：各自分类里每条素材的最大脸，取平均。

    取平均是为了抗姿态/表情：单条素材可能是侧脸，几条平均下来更稳。
    参考脸只给**源片**认人用（还有 --check 验映射），素材那边只看分类目录。
    """
    refs: dict[str, np.ndarray] = {}
    for category, person in people.items():
        features = []
        for asset_id in library.keys():
            path = Path(library.path_of(asset_id))
            if path.parent.name != category:
                continue
            hit = biggest_face_of(path, MODELS)
            if hit is not None:
                features.append(hit.feature.reshape(-1))
        if features:
            refs[person] = np.mean(features, axis=0)
        print(f"  参考脸 {person}：用 {len(features)} 条素材平均出来")
    return refs


def label_one(path, refs: dict[str, np.ndarray],
              people: dict[str, str]) -> tuple[str, float]:
    """这条素材里是谁。**只看分类目录**，其他分类一律素人（中性，两条片子都能用）。"""
    known = people.get(path.parent.name, "")
    if known:
        # 老师分类：目录说了算。分数只留着打印，用来盯"映射有没有变味"
        hit = biggest_face_of(path, MODELS)
        score = 0.0 if hit is None else max(similarity(hit.feature, ref)
                                           for ref in refs.values())
        return (known, score)
    return ("", 0.0)


def check(library: LocalLibrary, refs: dict[str, np.ndarray],
          people: dict[str, str]) -> int:
    """验参考脸分不分得开：自己人应该像自己人，而且不该像另一位。"""
    print("\n=== 分得开吗（自己人 / 像不像另一位）===")
    wrong = 0
    for asset_id in library.keys():
        path = Path(library.path_of(asset_id))
        expected = people.get(path.parent.name, "")
        if not expected:
            continue
        hit = biggest_face_of(path, MODELS)
        if hit is None:
            print(f"  {expected} {path.name[:22]:24} 没找到可用的脸")
            continue
        scores = {person: similarity(hit.feature, ref) for person, ref in refs.items()}
        best = max(scores, key=lambda key: scores[key])
        wrong += best != expected
        print(f"  {'✓' if best == expected else '✗'} {expected} {path.name[:22]:24} "
              + "  ".join(f"{person}={value:.3f}" for person, value in scores.items()))
    print(f"\n{'✅ 参考脸分得开' if not wrong else f'❌ 有 {wrong} 条认错了'}"
          f"（认人阈值 {CONFIDENT}，脸最小 {MIN_FACE_AREA} 像素）")
    return wrong


def tally(labels: dict, names) -> None:
    for group in sorted(names):
        rows = [value for value in labels.values() if value["file"].startswith(group + "/")]
        counts: dict[str, int] = {}
        for value in rows:
            key = value["person"] or "？（没认出来）"
            counts[key] = counts.get(key, 0) + 1
        print(f"  {group}: " + "、".join(f"{key} {n} 条" for key, n in sorted(counts.items())))


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    library = LocalLibrary.scan(config.library_dir)
    people = category_people(config)
    print(f"素材库 {len(library.keys())} 个 id，先做参考脸：")
    refs = references(library, people)
    if len(refs) < 2:
        print("参考脸不够（两位老师都得有）——先确认那两个分类里有清晰的人脸")
        return 1
    if "--check" in argv:
        return 1 if check(library, refs, people) else 0

    labels: dict[str, dict] = {}
    for asset_id in library.keys():
        path = Path(library.path_of(asset_id))
        person, score = label_one(path, refs, people)
        labels[asset_id] = {"person": person, "score": round(score, 3),
                            "source_hash": file_hash(path),
                            "file": f"{path.parent.name}/{path.name}"}
    print("\n=== 素材 ===")
    tally(labels, {Path(value["file"]).parent.name for value in labels.values()})

    print("\n=== 源片（整条）===")
    samples = json.loads((WORKSPACE / "samples.json").read_text(encoding="utf-8"))["samples"]
    for item in samples:
        path = config.library_dir / f"{item['asset_id']}.mp4"
        hit = biggest_face_of(path, MODELS)
        person, score = ("", 0.0) if hit is None else who_is(hit.feature, refs,
                                                             floor=CONFIDENT)
        labels[item["asset_id"]] = {"person": person, "score": round(score, 3),
                                    "source_hash": file_hash(path),
                                    "file": path.name}
        print(f"  {item['id']} → {person or '？没认出来'} 分数 {score:.3f}")

    OUTPUT.write_text(json.dumps(labels, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n落盘：{OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
