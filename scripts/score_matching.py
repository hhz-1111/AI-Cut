"""给一次配镜结果打分：跟原片标准答案对一遍，看看"像不像、接不接、有没有硬伤"。

这是开发期的尺子，**不上界面、不是给剪辑师看的分数**。用途：
  · 改提示词 / 换素材 / 扩库之后，自动看出哪条片子、哪一段退步了
  · 预筛阈值有没有调过头（文案兜底段变多就是信号）
  · 只有"总分"和"逐段最差"值得看，别拿它当审美判断

跑法：
    .venv\\Scripts\\python.exe scripts\\score_matching.py
    .venv\\Scripts\\python.exe scripts\\score_matching.py workspace/matching_runs/matching_xxx.json
    .venv\\Scripts\\python.exe scripts\\score_matching.py --against workspace/matching_runs/matching_yyy.json
    .venv\\Scripts\\python.exe scripts\\score_matching.py --details      # 印每片最差的几段

输出：workspace/matching_scores.json（程序用）+ 屏幕上一张表（人看）。
**不花钱**：只读本地报告和缓存，不调模型。
"""

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from matching_context import (  # noqa: E402
    WORKSPACE,
    load_context,
    loaded,
    profiles_of,
    project_of_film,
    style_of,
    units_for,
)
from server.domain.video.matching import FilmMatch  # noqa: E402
from server.domain.video.score import (  # noqa: E402
    FilmScore,
    score_film,
    summarize,
    worst_segments,
)
from server.infra.config import AppConfig  # noqa: E402

DEFAULT_REPORT = WORKSPACE / "matching_report.json"
OUTPUT = WORKSPACE / "matching_scores.json"


def main(argv: list[str]) -> int:
    report_path = _report_path(argv) or DEFAULT_REPORT
    against = _option_path(argv, "--against")
    report = json.loads(report_path.read_text(encoding="utf-8"))

    config = AppConfig.load(ROOT)
    context = load_context()
    profiles = profiles_of(config)
    by_id = {item.asset_id: item for item in profiles}
    films = score_all(report, context, config, by_id)
    if not films:
        print("报告里没有可打分的片子")
        return 1

    result = summarize(films)
    print_table(result)
    if "--details" in argv:
        print_details(result)
    if against.is_file():
        compare(result, score_all(json.loads(against.read_text(encoding="utf-8")),
                                  context, config, by_id), against)

    save(result, report_path)
    return 0


def score_all(report: dict, context: dict, config: AppConfig,
              by_id: dict) -> list[FilmScore]:
    """按报告里的每一条片子打分。报告里有但样片清单里没有的跳过（不猜）。"""
    samples = {item["id"]: item for item in loaded("samples.json")["samples"]}
    films: list[FilmScore] = []
    for name, rows in report.items():
        info = samples.get(name)
        if info is None:
            print(f"{name}: 样片清单里没有，跳过打分")
            continue
        script = context["scripts"][info["asset_id"]]
        guess = project_of_film(info, script, config)
        project = config.projects.by_id(guess.project_id)
        if project is None:
            print(f"{name}: 认不出项目，跳过打分")
            continue
        units = units_for(name, info, context["shots"], context["classes"],
                          context["labels"])
        style = style_of(name, units, project.id, config)
        film = FilmMatch.from_list(name, project.id, rows)
        films.append(score_film(film, units, by_id, style, project))
    return films


def print_table(result) -> None:
    print(f"{'片子':6s} {'段数':>4s} {'内容':>6s} {'风格':>6s} {'总分':>7s} "
          f"{'兜底':>4s} {'重复':>4s} {'硬伤':>4s}")
    for film in result.films:
        print(f"{film.film:6s} {film.segments:4d} {film.content * 100:6.1f} "
              f"{film.style * 100:6.1f} {film.total:7.1f} {film.fallback_segments:4d} "
              f"{film.reuse_count:4d} {len(film.constraints):4d}")
    print(f"\n整体：{result.overall:.1f} 分 ｜ {result.total_segments} 段 ｜ "
          f"文案兜底 {result.fallback_rate * 100:.0f}% ｜ "
          f"硬条件失败 {result.constraint_failures} 段")


def print_details(result) -> None:
    print("\n每片最差的段（先看这些，不用整条重看）：")
    for film in result.films:
        for match in worst_segments(film, 3):
            reasons = "；".join(match.constraints) or f"原片相似 {match.reference:.2f}"
            print(f"  {film.film} [{match.start_frame},{match.end_frame}) "
                  f"{match.score:.0f} 分 ｜ {match.strategy or '没标签'} ｜ {reasons}")


def compare(current, baseline: list[FilmScore], path: Path) -> None:
    """跟另一份报告比总分。只比两边都有的片子，退步的标出来。"""
    old = {film.film: film for film in baseline}
    common = [old[film.film] for film in current.films if film.film in old]
    print(f"\n对比 {path}：")
    for film in current.films:
        before = old.get(film.film)
        if before is None:
            print(f"  {film.film}: 基线里没有")
            continue
        delta = film.total - before.total
        mark = "退步" if delta < -0.5 else ("进步" if delta > 0.5 else "持平")
        print(f"  {film.film}: {before.total:.1f} → {film.total:.1f} "
              f"（{delta:+.1f}，{mark}）")
    if common:
        before = summarize(common).overall
        print(f"  整体（{len(common)} 条共同片子）：{before:.1f} → {current.overall:.1f} "
              f"（{current.overall - before:+.1f}）")


def save(result, report_path: Path) -> None:
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "report": str(report_path),
        "summary": {"overall": result.overall,
                    "total_segments": result.total_segments,
                    "fallback_rate": result.fallback_rate,
                    "constraint_failures": result.constraint_failures},
        "films": [film.to_dict() for film in result.films],
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n落盘：{OUTPUT.relative_to(ROOT)}")


def _report_path(argv: list[str]) -> Path | None:
    """第一个不是选项、也不是 --against 值的位置参数，就是报告路径。"""
    skip = False
    for item in argv:
        if item == "--against":
            skip = True
            continue
        if skip:
            skip = False
            continue
        if not item.startswith("-"):
            return Path(item)
    return None


def _option_path(argv: list[str], name: str) -> Path:
    for index, item in enumerate(argv):
        if item == name and index + 1 < len(argv):
            return Path(argv[index + 1])
    return Path("__missing__")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
