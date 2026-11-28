#!/usr/bin/env python
"""增量编辑性能实测：一次编辑的耗时/写盘/重算到底花在哪。

用真工程 `prj_eb177c7f378c`（1445 帧 / 23 行字幕 / 11 空镜 / 4 行整行特效 / 2 行花字）测：

  1. 保存：HTTP 往返、服务端拆解（读+解析 / 序列化 / 写盘 / history 快照 / manifest）、
     请求体字节、全量序列化字节 vs 真正变化的字节、乐观锁冲突写多少；
  2. 重算：预览 ASS 重建耗时/字节、改一行后特效/花字**烘焙 key 变了几个**、踢几次重烘；
  3. 连续拖动：按前端真实的 1200ms 自动保存 / 150ms 预览防抖建模，另给"每次操作立即
     提交"（空镜拖动）模型；
  4. 规模放大 2/3 倍（字幕行、空镜）确认瓶颈随规模增长。

工程目录**只读**：脚本把工程复制到临时目录，配置的 projects/output 都指临时目录，
真实 `workspace/projects` 一个字节不改。产物只落 `workspace/reports/incremental_edit/`。

重算那半边在 `scripts/bench/bench_edit_preview.py`（拆分只为守住 400 行）。

用法：`.venv\\Scripts\\python.exe scripts/bench/bench_edit_timeline.py`
"""

import argparse
import json
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

from bench_edit_preview import (edit_drag_preview, edited_timeline,  # noqa: E402
                               effect_line_indexes, json_bytes, measure, plain_line_index,
                               preview_metrics, query_cache_stats, save_micro,
                               scale_metrics, set_query_cache, timeline_lines)
from server.api import create_app  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.project import history as history_mod  # noqa: E402
from server.infra.project import manifest as manifest_mod  # noqa: E402
from server.infra.project.files import FileProjectRepository  # noqa: E402

PROJECT_ID = "prj_eb177c7f378c"
SOURCE_DIR = ROOT / "workspace/projects" / PROJECT_ID
OUT = ROOT / "workspace/reports/incremental_edit"
#: 前端真实常量：subtitleAutosave.AUTOSAVE_DELAY_MS / usePreviewAss 的 150ms 防抖
AUTOSAVE_DELAY_MS = 1200
PREVIEW_DEBOUNCE_MS = 150
DRAG_RATE = 30
DRAG_SEC = 2.0
#: 与前端 `lib/nudgeBatch.ts` 的窗口一致（改那边记得改这里）
NUDGE_BATCH_MS = 200
KB = 1024


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台默认 GBK，中文别乱码
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--runs", type=int, default=5, help="耗时重复次数（取中位数）")
    parser.add_argument("--scale", nargs="*", type=int, default=[2, 3])
    parser.add_argument("--preview-cache", action="store_true",
                        help="额外跑一轮预览查询缓存（CUT_PREVIEW_QUERY_CACHE）前后对比")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    bundle = _prepare()
    try:
        base = _load_timeline()
        report = {"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "project": {"id": PROJECT_ID, "frames": base.get("duration_frames"),
                              "fps": str(base.get("fps")), "canvas": base.get("canvas"),
                              "subtitleLines": len(timeline_lines(base)),
                              "brolls": len(base.get("brolls") or [])},
                  "source": _source_stats(base)}
        bundle["effectLines"] = effect_line_indexes(bundle["app"], base)
        report["project"]["effectRows"] = len(bundle["effectLines"])
        report["save"] = _save_metrics(bundle, base, args.runs)
        report["preview"] = preview_metrics(bundle["app"], base, args.runs,
                                            bundle["effectLines"])
        report["previewCached"] = None
        if args.preview_cache:
            report["previewCached"] = _preview_cache_metrics(bundle, base, args.runs)
        report["drag"] = _drag_metrics(report)
        report["scale"] = [scale_metrics(bundle["app"], bundle["repo"], bundle["client"],
                                         base, factor, args.runs)
                           for factor in args.scale]
        _write_json(out / "metrics.json", report)
        _print_summary(report)
        print(f"[report] {out / 'metrics.json'}")
    finally:
        shutil.rmtree(bundle["temp"], ignore_errors=True)


# ---------- 准备 ----------

def _prepare() -> dict:
    """把真工程复制到临时目录再起应用：真实 workspace 只读。"""
    temp = Path(tempfile.mkdtemp(prefix="cut-edit-bench-"))
    projects = temp / "projects"
    target = projects / PROJECT_ID
    target.mkdir(parents=True)
    for name in ("project.json", "manifest.json"):
        shutil.copyfile(SOURCE_DIR / name, target / name)
    if (SOURCE_DIR / "history").is_dir():
        shutil.copytree(SOURCE_DIR / "history", target / "history")
    # output_dir 指回 projects 根：migrate_layout 跳过老成片搬运，绝不碰真 workspace/output
    config = replace(AppConfig.load(), projects_dir=projects, output_dir=projects)
    app = create_app(config, repository=FileProjectRepository(projects))
    return {"temp": temp, "app": app, "repo": app.state.repository, "client": TestClient(app)}


def _load_timeline() -> dict:
    return json.loads((SOURCE_DIR / "project.json").read_text(encoding="utf-8"))["timeline"]


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _source_stats(timeline: dict) -> dict:
    """全量文档各段多大：判断"写全量"的成本天花板。"""
    lines, history = timeline_lines(timeline), list((SOURCE_DIR / "history").glob("*.json"))
    return {"projectJsonBytes": (SOURCE_DIR / "project.json").stat().st_size,
            "timelineIndentBytes": json_bytes(timeline, indent=True),
            "timelineCompactBytes": json_bytes(timeline),
            "subtitlesBytes": json_bytes(timeline.get("subtitles") or {}),
            "brollsBytes": json_bytes(timeline.get("brolls") or []),
            "avgLineBytes": round(sum(json_bytes(line) for line in lines) / max(len(lines), 1), 1),
            "historyFiles": len(history),
            "historyBytes": sum(path.stat().st_size for path in history)}


# ---------- 保存路径 ----------

def _patch_timed(client: TestClient, project_id: str, timeline: dict, runs: int) -> dict:
    """只量 PATCH：version 自己维护，别把 GET 混进保存耗时。"""
    holder = {"version": client.get(f"/api/projects/{project_id}").json()["version"]}

    def once():
        response = client.patch(f"/api/projects/{project_id}/timeline",
                                json={"version": holder["version"], "timeline": timeline})
        response.raise_for_status()
        holder["version"] = response.json()["version"]

    return measure(once, runs)


def _save_metrics(bundle: dict, base: dict, runs: int) -> dict:
    repo, client = bundle["repo"], bundle["client"]
    result = {"conflict": _conflict_metrics(bundle, repo.get(PROJECT_ID).version)}
    result["get"] = {**measure(lambda: client.get(f"/api/projects/{PROJECT_ID}"), runs),
                     "responseBytes": len(client.get(f"/api/projects/{PROJECT_ID}").content)}
    folder = repo.root / PROJECT_ID
    result["historyPrune"] = measure(lambda: history_mod._prune(folder / "history"), runs)
    from server.domain.project.models import timeline_fingerprint
    result["fingerprint"] = measure(lambda: timeline_fingerprint(base), runs)
    result["cases"] = {}
    for kind in ("text_plain", "text_effect", "style_position"):
        result["cases"][kind] = _save_case(bundle, base, kind, runs)
        stored = repo.get(PROJECT_ID)  # 写回基准内容，保证每个用例起点一致
        repo.save_timeline(PROJECT_ID, base, stored.version)
    return result


def _changed_parts(base: dict, edited: dict) -> dict:
    """真正变了哪几块：行级（只该 1 行）/ 样式级（全局）。"""
    before = ((base.get("subtitles") or {}).get("lines")) or []
    after = ((edited.get("subtitles") or {}).get("lines")) or []
    changed = [index for index, line in enumerate(after)
               if index >= len(before) or before[index] != line]
    style_changed = (base.get("subtitles") or {}).get("style") != (edited.get("subtitles") or {}).get("style")
    broll_changed = base.get("brolls") != edited.get("brolls")
    return {"rows": len(changed),
            "rowBytes": sum(json_bytes(after[index]) for index in changed),
            "styleBytes": json_bytes((edited.get("subtitles") or {}).get("style")) if style_changed else 0,
            "brollsChanged": broll_changed,
            "topLevelBytes": sum(json_bytes(edited.get(key)) for key in set(base) | set(edited)
                                 if base.get(key) != edited.get(key))}


def _save_case(bundle: dict, base: dict, kind: str, runs: int) -> dict:
    repo, client = bundle["repo"], bundle["client"]
    edited = edited_timeline(base, kind, bundle["effectLines"])
    body = {"version": repo.get(PROJECT_ID).version, "timeline": edited}
    response = client.patch(f"/api/projects/{PROJECT_ID}/timeline", json=body)
    response.raise_for_status()
    return {"http": _patch_timed(client, PROJECT_ID, edited, runs),
            "requestBytes": len(client.build_request(
                "PATCH", f"/api/projects/{PROJECT_ID}/timeline", json=body).content),
            "responseBytes": len(response.content),
            "fullTimelineBytes": json_bytes(base, indent=True),
            "changedParts": _changed_parts(base, edited),
            "writtenBytes": save_micro(repo, PROJECT_ID, edited, runs)}


def _conflict_metrics(bundle: dict, version: int) -> dict:
    """乐观锁冲突：只读不写，字节数应为 0。"""
    folder = bundle["repo"].root / PROJECT_ID
    history_before = len(list((folder / "history").glob("*.json")))
    project_before = (folder / "project.json").stat().st_size
    response = bundle["client"].patch(f"/api/projects/{PROJECT_ID}/timeline",
                                      json={"version": version - 1, "timeline": {}})
    return {"status": response.status_code,
            "bytesWritten": (folder / "project.json").stat().st_size - project_before,
            "historyDelta": len(list((folder / "history").glob("*.json"))) - history_before}


def _preview_cache_metrics(bundle: dict, base: dict, runs: int) -> dict:
    """同一份数据跑缓存开/关：稳态预览 + 模拟拖参数（每次改一行）。"""
    app = bundle["app"]
    plain, effect = plain_line_index(base, bundle["effectLines"]), bundle["effectLines"][0]
    set_query_cache(app, False)
    drag_off = {"plain": edit_drag_preview(app, base, plain, runs),
                "effect": edit_drag_preview(app, base, effect, runs)}
    set_query_cache(app, True)
    cached = preview_metrics(app, base, runs, bundle["effectLines"])
    drag_on = {"plain": edit_drag_preview(app, base, plain, runs),
               "effect": edit_drag_preview(app, base, effect, runs)}
    result = {"preview": cached, "dragOff": drag_off, "dragOn": drag_on,
              "cacheStats": query_cache_stats(app)}
    set_query_cache(app, False)
    return result


# ---------- 拖动 / 规模 ----------

def _drag_metrics(report: dict) -> dict:
    """三种真实交互：字幕草稿（防抖）/ 空镜指针拖动（松手提交一次）/
    键盘方向键连续微调（每次按键一次提交，自动重复可达 30 次/秒）。"""
    save = report["save"]["cases"]["text_plain"]
    save_ms, writes = save["http"]["medianMs"], save["writtenBytes"]["bytes"]["total"]
    get_ms = report["save"]["get"]["medianMs"]
    preview_ms = report["preview"]["baseline"]["medianMs"]
    edits = int(DRAG_RATE * DRAG_SEC)
    merged = int(DRAG_SEC * 1000 / NUDGE_BATCH_MS)   # 合并窗口数 = 实际提交次数
    return {"rate": DRAG_RATE, "dragSec": DRAG_SEC, "edits": edits,
            "nudgeBatchMs": NUDGE_BATCH_MS,
            "modelAutosave": {"saves": 1, "previewRequests": 1, "writtenBytes": writes,
                              "serverMs": round(save_ms + preview_ms, 2),
                              "ifNoDebounce": {"saves": edits, "writtenBytes": writes * edits}},
            "modelPointerDrag": {"note": "useTimelineDrag：拖动中只本地预览，pointerup 提交一次",
                                 "saves": 1, "getProject": 1, "writtenBytes": writes,
                                 "serverMs": round(save_ms + get_ms, 2)},
            "modelNudgeUnbatched": {"note": "改造前：每次按键一次提交",
                                    "saves": edits, "writtenBytes": writes * edits},
            "modelNudgeMerged": {"note": f"改造后：{NUDGE_BATCH_MS}ms 合并一次提交",
                                 "saves": merged, "writtenBytes": writes * merged,
                                 "serverMsPerSave": save_ms,
                                 "getProjectEach": merged,
                                 "previewRequestsPerSec": round(
                                     1000 / PREVIEW_DEBOUNCE_MS, 1),
                                 "previewMsPerSec": round(
                                     1000 / PREVIEW_DEBOUNCE_MS * preview_ms, 1)}}


# ---------- 输出 ----------# ---------- 输出 ----------

def _print_summary(report: dict) -> None:
    source, project = report["source"], report["project"]
    print(f"[project] {project['frames']} 帧 / {project['subtitleLines']} 行字幕 / "
          f"{project['brolls']} 空镜；project.json {source['projectJsonBytes'] / KB:.1f}KB / "
          f"timeline {source['timelineIndentBytes'] / KB:.1f}KB")
    for kind, case in report["save"]["cases"].items():
        timing, written = case["writtenBytes"]["timings"], case["writtenBytes"]["bytes"]
        print(f"[save:{kind}] HTTP {case['http']['medianMs']}ms / 服务端 {timing['totalMs']}ms"
              f"（读 {timing['readParseMs']} 序列化 {timing['serializeMs']} "
              f"写 {timing['writeEstimateMs']} history {timing['historyMs']} "
              f"manifest {timing['manifestMs']}，写 {case['writtenBytes']['writes']['filesPerSave']} 个文件）"
              f" / 写盘 {written['total'] / KB:.1f}KB / "
              f"请求体 {case['requestBytes']}B / 全量 {case['fullTimelineBytes']}B / "
              f"变更 {case['changedParts']['rows']} 行 {case['changedParts']['rowBytes']}B")
    print(f"[conflict] {report['save']['conflict']} / history prune "
          f"{report['save']['historyPrune']['medianMs']}ms / 指纹 "
          f"{report['save']['fingerprint']['medianMs']}ms / get 工程 "
          f"{report['save']['get']['medianMs']}ms")
    preview = report["preview"]
    print(f"[preview 拆解] {preview['breakdown']}")
    print(f"[preview] {preview['baseline']['medianMs']}ms / 响应 "
          f"{preview['baseline']['result']['responseBytes']}B / 纯 ASS 兜底 "
          f"{preview['fallbackWithoutEffects']['medianMs']}ms")
    for kind, case in preview["cases"].items():
        print(f"[preview:{kind}] {case['medianMs']}ms / ASS 变={case['assChanged']} / "
              f"特效 key 变 {case['effectKeys']['changed']}/{case['effectTotal']}"
              f"（消失 {case['effectKeys']['missing']}）/ 花字 key 变 "
              f"{case['huaziKeys']['changed']}/{case['huaziTotal']} / "
              f"重烘 {case['bakeRequests']}")
    drag = report["drag"]
    print(f"[drag] 字幕防抖：{drag['modelAutosave']['saves']} 次写 "
          f"{drag['modelAutosave']['writtenBytes'] / KB:.1f}KB；空镜指针拖动："
          f"{drag['modelPointerDrag']['saves']} 次写 "
          f"{drag['modelPointerDrag']['writtenBytes'] / KB:.1f}KB + 1 次 GET；"
          f"键盘微调未合并：{drag['modelNudgeUnbatched']['saves']} 次写 "
          f"{drag['modelNudgeUnbatched']['writtenBytes'] / KB:.1f}KB；合并后："
          f"{drag['modelNudgeMerged']['saves']} 次写 "
          f"{drag['modelNudgeMerged']['writtenBytes'] / KB:.1f}KB")
    cached = report.get("previewCached")
    if cached:
        print(f"[preview cache] 稳定预览 {report['preview']['baseline']['medianMs']}ms → "
              f"{cached['preview']['baseline']['medianMs']}ms；改普通行文字 "
              f"{cached['dragOff']['plain']['medianMs']}ms → "
              f"{cached['dragOn']['plain']['medianMs']}ms；改特效行文字（该行必 miss）"
              f"{cached['dragOff']['effect']['medianMs']}ms → "
              f"{cached['dragOn']['effect']['medianMs']}ms；统计 {cached['cacheStats']}")
    for case in report["scale"]:
        print(f"[scale x{case['factor']}] {case['lines']} 行 / HTTP "
              f"{case['http']['medianMs']}ms / 服务端 {case['server']['timings']['totalMs']}ms / "
              f"写盘 {case['writtenBytes']['total'] / KB:.1f}KB / "
              f"预览 {case['preview']['medianMs']}ms / 特效 {case['preview']['effects']} 行")


if __name__ == "__main__":
    main()
