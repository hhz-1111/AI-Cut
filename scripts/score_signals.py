"""拿 AI 标注当标准答案，量一量"四路信号"到底够不够用。

跑法：.venv\\Scripts\\python.exe scripts/score_signals.py

为什么要这一步：信号法最大的诱惑是"看起来很准"。不拿标准答案量一遍，
就会一路调到"我觉得可以了"为止 —— 那不是工程，那是自我安慰。

输出一张对照表 + 每路信号的区分度（口播组和空镜组的中位数差多少）。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIGNALS = ROOT / "workspace" / "signals.json"
LABELS = ROOT / "workspace" / "labels_ai.json"

# 信号的名字 → 怎么读：True 表示"值越小越像口播"
SIGNAL_NAMES = {
    "background_motion": "背景动",
    "mouth_motion": "嘴动",
    "face_area": "脸占比",
    "face_ratio": "有脸比例",
}


def main() -> int:
    signals = _load(SIGNALS)
    labels = _load(LABELS)

    rows = _join(signals, labels)
    if not rows:
        print("没对上任何一段 —— 先跑 run_signals.py 和 label_with_ai.py")
        return 1

    print(f"对上了 {len(rows)} 段（AI 判口播 {sum(1 for r in rows if r['type'] == '口播')} 段）\n")
    _print_separation(rows)
    _print_best_threshold(rows)
    _print_intervals()
    _print_mistakes(rows)
    return 0


def _print_intervals() -> None:
    """把 AI 标注喂给检测器的那套规则，看 141 个镜头会拼成几个建议区间。

    这一步是"规则本身合不合理"的检验：合并得太碎（几十张卡片）或者
    合并得太大（一段吞掉半条片子）都不对。
    """
    sys.path.insert(0, str(ROOT / "apps"))
    from server.domain.video import Shot, detect_brolls

    shots_by_sample = _load(ROOT / "workspace" / "shots.json")
    labels = _load(LABELS)

    print("规则跑一遍（AI 判定 + 滞回 + 合并 + 片头保护）：")
    print(f"{'样片':5s} {'镜头':>4s} {'空镜镜头':>7s} {'建议区间':>7s}  区间（秒）")

    totals = [0, 0, 0]
    for name, segments in sorted(shots_by_sample.items()):
        named = labels.get(name, {})
        if len(named) != len(segments):
            continue
        counts = _one_sample(name, segments, named, Shot, detect_brolls)
        totals = [a + b for a, b in zip(totals, counts)]

    print(f"{'合计':5s} {totals[0]:4d} {totals[1]:7d} {totals[2]:7d}")
    print(f"（{totals[0]} 个镜头合并成 {totals[2]} 个建议区间，"
          f"平均每个区间 {totals[1] / max(totals[2], 1):.1f} 个镜头）\n")


def _one_sample(name: str, segments: list, named: dict, Shot, detect_brolls) -> list[int]:
    """跑一条片子，返回 [镜头数, 空镜镜头数, 建议区间数]。"""
    shots = [Shot(s["start_frame"], s["end_frame"]) for s in segments]
    scores = [0.95 if named[str(i)]["type"] == "非口播" else 0.05
              for i in range(len(segments))]
    reasons = [named[str(i)]["reason"] for i in range(len(segments))]
    intervals = detect_brolls(shots, scores, reasons)

    spans = " ".join(f"{i.start_frame / 30:.0f}-{i.end_frame / 30:.0f}" for i in intervals)
    broll_shots = sum(1 for score in scores if score > 0.5)
    print(f"{name:5s} {len(shots):4d} {broll_shots:7d} {len(intervals):7d}  {spans}")
    return [len(shots), broll_shots, len(intervals)]


def _join(signals: dict, labels: dict) -> list[dict]:
    rows = []
    for name, segments in signals.items():
        named = labels.get(name, {})
        for shot in segments:
            label = named.get(str(shot["index"]))
            if label:
                rows.append({**shot, "sample": name, **label})
    return rows


def _split(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    return ([r for r in rows if r["type"] == "口播"],
            [r for r in rows if r["type"] == "非口播"])


def _print_separation(rows: list[dict]) -> None:
    """看每路信号把两组分开的程度。重叠越小越有用。"""
    talk, other = _split(rows)
    print("每路信号的分布（中位数）：")
    print(f"{'信号':10s} {'口播中位':>9s} {'空镜中位':>9s} {'口播范围':>16s} {'空镜范围':>16s}")
    for key, title in SIGNAL_NAMES.items():
        a = sorted(r[key] for r in talk)
        b = sorted(r[key] for r in other)
        print(f"{title:10s} {_median(a):9.2f} {_median(b):9.2f} "
              f"{f'{a[0]:.2f}~{a[-1]:.2f}':>16s} {f'{b[0]:.2f}~{b[-1]:.2f}':>16s}")
    print()


def _print_best_threshold(rows: list[dict]) -> None:
    """拿"背景动"当单路判断，扫一遍阈值，看最好能到多少。

    用 PRD 的两个指标：**召回率**（该换的空镜有没有找出来）和
    **误报率**（把口播错当成空镜的比例）。
    """
    talk, other = _split(rows)
    print("只靠「背景动」一个信号，扫阈值（判定为空镜 = 背景动 > 阈值）：")
    print(f"{'阈值':>6s} {'召回率':>8s} {'误报率':>8s}")

    for threshold in (0.3, 0.5, 0.8, 1.0, 1.5, 2.0, 3.0):
        recalled = sum(1 for r in other if r["background_motion"] > threshold)
        false_alarm = sum(1 for r in talk if r["background_motion"] > threshold)
        print(f"{threshold:6.1f} {recalled / max(len(other), 1) * 100:7.0f}% "
              f"{false_alarm / max(len(talk), 1) * 100:7.0f}%")
    print()
    print("PRD 要求：召回率 ≥ 90%、误报率 ≤ 15%\n")


def _print_mistakes(rows: list[dict], threshold: float = 1.5) -> None:
    """把判错的段落列出来 —— 这些才是改进检测器的线索。"""
    wrong = [r for r in rows
             if (r["background_motion"] > threshold) != (r["type"] == "非口播")]
    print(f"阈值 {threshold} 时判错的 {len(wrong)} 段：")
    for row in sorted(wrong, key=lambda r: (r["sample"], r["index"]))[:25]:
        truth = row["type"]
        guess = "非口播" if row["background_motion"] > threshold else "口播"
        print(f"  {row['sample']} 第{row['index']:2d}段 {row['start_sec']:5.1f}s "
              f"背景动{row['background_motion']:6.2f} 实际={truth} 判成={guess} "
              f"｜{row['reason'][:30]}")


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    return values[len(values) // 2]


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
