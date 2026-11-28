"""把样片的原片空镜逐段配镜，出一份能人工复核的报告。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\test_matching.py          # 全部
    .venv\\Scripts\\python.exe scripts\\test_matching.py v01      # 单条

**不重新跑检测**：镜头（shots.json）和逐镜头分类（shot_classes.json）都是现成的，
配镜单元 = 原片自己的空镜镜头（标准答案）。钱的唯一去处是配镜本身（纯文字，一条几秒）。

流程：认项目（文案/位置）→ 学这条片子的空镜思路（scene_labels.json）→
逐镜头预筛（只从这个项目的库、按思路像不像排）→ 模型挑 → 铺满 → 自动检查。

输出 workspace/matching_report.json；屏幕上再打一份人话报告。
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
from server.domain.video.copy_reading import read_by_rules, windows_for  # noqa: E402
from server.domain.video.match import MIN_PIECE_FRAMES, loopable  # noqa: E402
from server.domain.video.matching import FilmMatch, match_film  # noqa: E402
from server.domain.video.retrieval import project_pool  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.video import reuse  # noqa: E402
from server.infra.video.choose import MODEL, PROMPT_VERSION, mimo_chooser  # noqa: E402
from server.infra.video.matching_cache import cached_chooser  # noqa: E402

PICKS_CACHE = WORKSPACE / "matching_picks_cache.json"
REUSE_HISTORY = WORKSPACE / "reuse_history.json"


def run_film(name: str, info: dict, context: dict, config: AppConfig,
             profiles: list, avoid: set[str],
             stats: dict) -> FilmMatch | None:
    script = context["scripts"][info["asset_id"]]
    guess = project_of_film(info, script, config)
    project = config.projects.by_id(guess.project_id)
    if project is None:
        raise SystemExit(f"{name}: 认不出是哪个项目的片子，先人工确认（"
                         f"文案方向/位置/认脸都没对上）")
    if not project_pool(profiles, project.id):
        print(f"{name}: 跳过 —— 「{project.id}」项目还没有空镜素材"
              f"（放进 library/{project.id}/分类/ 后直接重跑）")
        return None
    units = units_for(name, info, context["shots"], context["classes"],
                      context["labels"])
    style = style_of(name, units, project.id, config)
    pairs = [row for row in context["pairs"] if row["name"] == name]
    chooser = cached_chooser(mimo_chooser(config.vision_api_key, pairs=pairs),
                             PICKS_CACHE, model=MODEL, prompt_version=PROMPT_VERSION)
    print(f"{name}: {project.id} ｜ 原片空镜 {len(units)} 个 ｜ {style.brief()}",
          flush=True)
    # 开发报告走规则版文案理解（不额外花钱）；线上按模型理解，规则兜底。
    readings = [read_by_rules(window, project) for window in windows_for(script, units)]
    result = match_film(name, units, script, profiles, chooser, project, style,
                        avoid=avoid, readings=readings)
    stats["hits"] += chooser.stats["hits"]
    stats["misses"] += chooser.stats["misses"]
    return result


def describe(result: FilmMatch, by_id: dict) -> None:
    modes = "、".join(f"{mode} {count} 段" for mode, count in result.modes.items())
    print(f"\n===== {result.film}：{len(result.matches)} 段 ｜ {modes} =====")
    for match in result.matches:
        print(f"  [{match.start_frame},{match.end_frame})  {match.frame_count / 30:.1f}秒 "
              f"铺满 {match.covered}/{match.frame_count} 帧 ｜ {match.mode}"
              f"（原片相似 {match.reference_score:.2f}）")
        if match.script_text:
            print(f"      文案：{match.script_text[:80]}")
        for pick in match.picks[:3]:
            item = by_id.get(pick.asset_id)
            name = f"{item.project}/{item.group}" if item else pick.asset_id
            print(f"      挑：{name} —— {pick.why[:60]}")


def checks(results: dict[str, FilmMatch], by_id: dict) -> list[str]:
    """自动能查的：铺满了没有、渲不渲染得出来、有没有串项目。"""
    problems: list[str] = []
    for result in results.values():
        for match in result.matches:
            if match.note:
                continue
            if match.covered != match.frame_count:
                problems.append(f"{result.film} [{match.start_frame},{match.end_frame}) 没铺满")
            for piece in match.pieces:
                item = by_id.get(piece.asset_id)
                if item is None:
                    problems.append(f"{result.film} 用了不存在的素材 {piece.asset_id}")
                    continue
                if not loopable(piece.frame_count, item.frames):
                    problems.append(f"{result.film} [{piece.start_frame},{piece.end_frame}) 循环太多")
                if piece.frame_count < MIN_PIECE_FRAMES:
                    problems.append(f"{result.film} [{piece.start_frame},{piece.end_frame}) 太短")
                if item.project != result.project:
                    problems.append(f"{result.film} 是{result.project}的，却配了"
                                    f"{item.project}的素材（{piece.asset_id}）")
    return problems


def save(results: dict[str, FilmMatch]) -> Path:
    target = WORKSPACE / "matching_report.json"
    kept = loaded("matching_report.json") if target.is_file() else {}
    kept.update({name: result.to_list() for name, result in results.items()})
    payload = json.dumps(kept, ensure_ascii=False, indent=2)
    target.write_text(payload, encoding="utf-8")
    runs = WORKSPACE / "matching_runs"
    runs.mkdir(parents=True, exist_ok=True)
    snapshot = runs / f"matching_{datetime.now():%Y%m%d_%H%M%S}.json"
    snapshot.write_text(payload, encoding="utf-8")
    return snapshot


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    if not config.has_vision_key():
        print("没有 MIMO_API_KEY，跑不了")
        return 1
    only = [item for item in argv if not item.startswith("-")]
    context = load_context()
    profiles = profiles_of(config)
    by_id = {item.asset_id: item for item in profiles}
    # 全量重跑 = 重新排一遍跨片去重；单跑几条 = 保留别的片子的记录，避免把重复又带回来
    history = reuse.load_history(REUSE_HISTORY) if only else {}
    stats = {"hits": 0, "misses": 0}
    print(f"空镜画像 {len(profiles)} 条（只含项目分类里的素材）\n")

    results: dict[str, FilmMatch] = {}
    for info in loaded("samples.json")["samples"]:
        name = info["id"]
        if only and name not in only:
            continue
        avoid = reuse.avoid_for(info["asset_id"], history)
        result = run_film(name, info, context, config, profiles, avoid, stats)
        if result is None:
            continue
        results[name] = result
        reuse.record(history, info["asset_id"], used_hashes(result, by_id))
        describe(result, by_id)

    problems = checks(results, by_id)
    saved = save(results)
    reuse.save_history(REUSE_HISTORY, history)
    print(f"\n配镜缓存：命中 {stats['hits']} 段，重算 {stats['misses']} 段"
          f"（缓存 {PICKS_CACHE.relative_to(ROOT)}）")
    print("自动检查：" + ("全过（每段铺满、每片渲染得出来、没有串项目）" if not problems
                        else "有问题：" + "；".join(problems)))
    print(f"\n落盘：{saved.relative_to(ROOT)}")
    return 0


def used_hashes(result: FilmMatch, by_id: dict) -> set[str]:
    """这条片子实际用了哪些素材内容（跨片去重按内容算，不按 id）。"""
    hashes: set[str] = set()
    for match in result.matches:
        for piece in match.pieces:
            profile = by_id.get(piece.asset_id)
            if profile is not None:
                hashes.add(profile.content_hash or profile.asset_id)
    return hashes


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
