"""增量编辑测量里"重算/局部失效"那半边的探针（被 `bench_edit_timeline.py` 调用）。

拆出来只为守住 AGENTS 400 行：主脚本管保存/写盘/拖动/报告，这里管预览 ASS 重建、
烘焙 key 变化、规模放大。所有测量都不改真实工程（主脚本负责只读复制）。

对外只有：`measure` / `json_bytes` / `timeline_lines` / `edited_timeline` /
`preview_metrics` / `scale_metrics`。
"""

import copy
import json
import statistics
import time
from pathlib import Path

from server.api.preview_subtitles import preview_ass
from server.infra.project import history as history_mod
from server.infra.project import manifest as manifest_mod
from server.api.schemas_preview import PreviewSubtitlesRequest

#: 前端 `usePreviewAss` 的防抖间隔：拖滑杆时预览请求的真实频率上限
PREVIEW_DEBOUNCE_MS = 150
#: 预览画质档位；540 是默认档，也是拖参数时最常走的一档
PREVIEW_QUALITY = 540


def measure(fn, runs: int) -> dict:
    """预热一次再取中位/最差：排除导入/页缓存的一次性开销。"""
    fn()
    samples = []
    for _ in range(max(runs, 3)):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {"medianMs": round(statistics.median(samples), 3),
            "worstMs": round(samples[-1], 3)}


def json_bytes(value, indent: bool = False) -> int:
    text = json.dumps(value, ensure_ascii=False, indent=2 if indent else None,
                      separators=None if indent else (",", ":"))
    return len(text.encode("utf-8"))


def timeline_lines(timeline: dict) -> list[dict]:
    return list(((timeline.get("subtitles") or {}).get("lines")) or [])


def effect_line_indexes(app, timeline: dict) -> list[int]:
    """真出整行特效的行（跑一次预览，用返回的 effects 文本对回行号）。"""
    texts = {item["text"] for item in _preview_once(app, timeline, False)["result"]["effects"]}
    return [index for index, line in enumerate(timeline_lines(timeline))
            if line.get("text") in texts]


def edited_timeline(timeline: dict, kind: str, effect_lines=()) -> dict:
    """三种典型编辑：改普通行文字 / 改特效行文字 / 改全局样式位置。"""
    edited = copy.deepcopy(timeline)
    lines = timeline_lines(edited)
    if kind == "style_position":
        edited["subtitles"]["style"]["position_x"] = 0.45
        return edited
    if kind == "text_plain":
        index = next(i for i, line in enumerate(lines)
                     if not line.get("animation") and not line.get("huazi"))
    else:
        index = effect_lines[0]
    lines[index]["text"] += "改"
    return edited


def save_micro(repo, project_id: str, timeline: dict, runs: int) -> dict:
    """服务端保存拆解：直接调 repository，并给 history/manifest 打点。"""
    timers: dict[str, float] = {}
    calls = {"history": 0, "manifest": 0}
    originals = (history_mod.record, manifest_mod.sync)

    def wrap(name, fn):
        def inner(*args, **kwargs):
            started = time.perf_counter()
            value = fn(*args, **kwargs)
            timers[name] = timers.get(name, 0.0) + (time.perf_counter() - started) * 1000
            calls[name] += 1
            return value
        return inner

    def save():
        repo.save_timeline(project_id, timeline, repo.get(project_id).version)

    history_mod.record = wrap("history", originals[0])
    manifest_mod.sync = wrap("manifest", originals[1])
    try:
        total = measure(save, runs)["medianMs"]
        read = measure(lambda: repo.get(project_id), runs)["medianMs"]
        record = repo.get(project_id)
        serialize = measure(lambda: json.dumps(record.to_dict(), ensure_ascii=False,
                                               indent=2), runs)["medianMs"]
    finally:
        history_mod.record, manifest_mod.sync = originals
    folder = repo.root / project_id
    newest = max((folder / "history").glob("*.json"),
                 key=lambda path: path.stat().st_mtime)
    project_bytes = (folder / "project.json").stat().st_size
    manifest_bytes = (folder / "manifest.json").stat().st_size
    history_ms, manifest_ms = (timers.get("history", 0.0) / runs,
                              timers.get("manifest", 0.0) / runs)
    return {"timings": {"totalMs": total, "readParseMs": read, "serializeMs": serialize,
                        "historyMs": round(history_ms, 3), "manifestMs": round(manifest_ms, 3),
                        "writeEstimateMs": round(max(total - read - serialize - history_ms
                                                      - manifest_ms, 0.0), 3)},
            "writes": {"saves": calls["history"],
                       "manifestSyncs": calls["manifest"],
                       "filesPerSave": 2 + (1 if calls["manifest"] else 0)},
            "bytes": {"projectJson": project_bytes, "historySnapshot": newest.stat().st_size,
                      "manifest": manifest_bytes if calls["manifest"] else 0,
                      "total": project_bytes + newest.stat().st_size
                      + (manifest_bytes if calls["manifest"] else 0)}}


def set_query_cache(app, enabled: bool) -> None:
    """临时切 ``CUT_PREVIEW_QUERY_CACHE`` 的效果：直接换 config 字段（AppConfig 是 frozen）。"""
    from dataclasses import replace as dataclass_replace

    app.state.config = dataclass_replace(app.state.config, preview_query_cache=enabled)
    cache = getattr(app.state, "_preview_effect_cache", None)
    if cache is not None:
        cache.clear()


def query_cache_stats(app) -> dict | None:
    cache = getattr(app.state, "_preview_effect_cache", None)
    return cache.stats() if cache is not None else None


def plain_line_index(base: dict, effect_lines) -> int:
    """挑一行"不挂整行特效/花字"的普通字幕（改它的文字不该让特效 query 失效）。"""
    lines = (base.get("subtitles") or {}).get("lines") or []
    for index, line in enumerate(lines):
        if index not in effect_lines and not line.get("huazi"):
            return index
    return 0


def edit_drag_preview(app, base: dict, index: int, runs: int = 6) -> dict:
    """模拟"拖参数/打字"：每次请求只改第 index 行文字，逐次计时。"""
    samples = []
    source = base.get("subtitles") or {}
    for step in range(1, runs + 1):
        lines = [dict(line) for line in source.get("lines") or []]
        lines[index]["text"] = f"{lines[index].get('text', '')}改{step}"
        body = PreviewSubtitlesRequest(
            subtitles={"enabled": source.get("enabled", True),
                       "style": source.get("style") or {}, "lines": lines},
            canvas={"w": base["canvas"]["w"], "h": base["canvas"]["h"]},
            fps=str(base.get("fps") or "25"))
        started = time.perf_counter()
        preview_ass(app.state, body, gl=True, quality=PREVIEW_QUALITY)
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {"samples": len(samples), "medianMs": round(statistics.median(samples), 3),
            "worstMs": round(samples[-1], 3)}


def preview_body(timeline: dict) -> PreviewSubtitlesRequest:
    canvas = timeline.get("canvas") or {}
    return PreviewSubtitlesRequest(subtitles=timeline.get("subtitles") or {},
                                   canvas={"w": canvas.get("w", 720),
                                           "h": canvas.get("h", 1280)},
                                   fps=str(timeline.get("fps") or "25"))


def _preview_once(app, timeline: dict, gl: bool) -> dict:
    """跑一次预览并数"会踢几次后台重烘"（把 request 换成计数器，不真排任务）。"""
    requests = []
    baker = app.state.effect_baker
    queue = baker.preview if baker is not None else None
    original = queue.request if queue is not None else None
    if queue is not None:
        queue.request = lambda spec, rate: requests.append(spec.text)
    try:
        result = preview_ass(app.state, preview_body(timeline), gl=gl, quality=PREVIEW_QUALITY)
    finally:
        if queue is not None:
            queue.request = original
    return {"result": result, "bakeRequests": len(requests),
            "glPending": bool(result.get("gl_pending")),
            "responseBytes": json_bytes(result)}


def preview_timed(app, timeline: dict, gl: bool, runs: int) -> dict:
    _preview_once(app, timeline, gl)  # 预热
    samples, last = [], None
    for _ in range(max(runs, 3)):
        started = time.perf_counter()
        last = _preview_once(app, timeline, gl)
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {"medianMs": round(statistics.median(samples), 3), "result": last}


def _key_changes(before: dict, after: dict, collection: str) -> dict:
    """按行文本配对：哪些行的材料地址（=烘焙 key）变了/消失/新出现。"""
    left = {item.get("text", ""): item.get("image_url", "") for item in before[collection]}
    right = {item.get("text", ""): item.get("image_url", "") for item in after[collection]}
    return {"total": len(before[collection]),
            "changed": sum(1 for name, key in right.items()
                           if name in left and left[name] != key),
            "missing": sum(1 for name in left if name not in right),
            "new": sum(1 for name in right if name not in left)}


def preview_breakdown(app, timeline: dict) -> dict:
    """预览一次的各阶段耗时：行解析 / 整行特效查询 / 花字 / ASS 生成。"""
    import server.api.preview_subtitles as pv

    names = ("_context_of", "_lines_of", "effects_of", "_huazi_of", "build")
    originals = {name: getattr(pv, name) for name in names}
    timers: dict[str, float] = {}

    def wrap(name):
        def inner(*args, **kwargs):
            started = time.perf_counter()
            value = originals[name](*args, **kwargs)
            timers[name] = timers.get(name, 0.0) + (time.perf_counter() - started) * 1000
            return value
        return inner

    for name in names:
        setattr(pv, name, wrap(name))
    try:
        started = time.perf_counter()
        preview_ass(app.state, preview_body(timeline), gl=True, quality=PREVIEW_QUALITY)
        total = (time.perf_counter() - started) * 1000
    finally:
        for name, fn in originals.items():
            setattr(pv, name, fn)
    return {"totalMs": round(total, 3),
            "byStageMs": {name: round(value, 3) for name, value in timers.items()}}


def preview_metrics(app, base: dict, runs: int, effect_lines=()) -> dict:
    """预览成本 + "改一行到底让几个烘焙 key 失效"。"""
    baseline = preview_timed(app, base, True, runs)
    result = {"baseline": baseline,
              "breakdown": preview_breakdown(app, base),
              "requestBytes": json_bytes(preview_body(base).model_dump()),
              "fallbackWithoutEffects": preview_without_effects(app, base, runs),
              "cases": {}}
    for kind in ("text_plain", "text_effect", "style_position"):
        edited = edited_timeline(base, kind, effect_lines)
        timed = preview_timed(app, edited, True, runs)
        before, after = baseline["result"], timed["result"]
        result["cases"][kind] = {
            "medianMs": timed["medianMs"],
            "requestBytes": json_bytes(preview_body(edited).model_dump()),
            "assChanged": before["result"]["ass"] != after["result"]["ass"],
            "assBytes": len(after["result"]["ass"].encode("utf-8")),
            "responseBytes": after["responseBytes"],
            "bakeRequests": after["bakeRequests"],
            "effectKeys": _key_changes(before["result"], after["result"], "effects"),
            "huaziKeys": _key_changes(before["result"], after["result"], "huazi"),
            "effectTotal": len(before["result"]["effects"]),
            "huaziTotal": len(before["result"]["huazi"]),
            "glPending": after["glPending"],
        }
    return result


def preview_without_effects(app, timeline: dict, runs: int) -> dict:
    """纯 ASS 成本：临时摘掉整行特效烘焙器，走"烘不出来就留在 ASS"的兜底路径。"""
    baker = app.state.effect_baker
    app.state.effect_baker = None
    try:
        timed = preview_timed(app, timeline, False, runs)
        return {"medianMs": timed["medianMs"],
                "assBytes": len(timed["result"]["result"]["ass"].encode("utf-8"))}
    finally:
        app.state.effect_baker = baker


def scale_metrics(app, repo, client, base: dict, factor: int, runs: int) -> dict:
    """把字幕行/空镜放大 factor 倍，看保存字节和预览耗时怎么涨。"""
    scaled = scaled_timeline(base, factor)
    record = repo.create(f"bench-{factor}x", scaled)
    project_id = record.id
    for _ in range(49):  # 先真写 50 版，让 history prune 的扫描成本和真工程一致
        repo.save_timeline(project_id, scaled, repo.get(project_id).version)
    holder = {"version": repo.get(project_id).version}

    def once():
        response = client.patch(f"/api/projects/{project_id}/timeline",
                                json={"version": holder["version"], "timeline": scaled})
        response.raise_for_status()
        holder["version"] = response.json()["version"]

    once()  # 预热 + 把最新版本写进 holder
    preview = preview_timed(app, scaled, False, runs)
    folder = repo.root / project_id
    newest = max((folder / "history").glob("*.json"),
                 key=lambda path: path.stat().st_mtime)
    project_bytes = (folder / "project.json").stat().st_size
    body = {"version": holder["version"], "timeline": scaled}
    return {"factor": factor, "projectId": project_id, "lines": len(timeline_lines(scaled)),
            "http": measure(once, runs), "server": save_micro(repo, project_id, scaled, runs),
            "requestBytes": len(client.build_request(
                "PATCH", f"/api/projects/{project_id}/timeline", json=body).content),
            "writtenBytes": {"projectJson": project_bytes,
                             "historySnapshot": newest.stat().st_size,
                             "total": project_bytes + newest.stat().st_size},
            "preview": {"medianMs": preview["medianMs"],
                        "assBytes": len(preview["result"]["result"]["ass"].encode("utf-8")),
                        "effects": len(preview["result"]["result"]["effects"]),
                        "huazi": len(preview["result"]["result"]["huazi"])}}


def scaled_timeline(base: dict, factor: int) -> dict:
    """字幕行/空镜放大 factor 倍：复制并错开 1 帧，保证是更大的合法文档。"""
    scaled = copy.deepcopy(base)
    lines = timeline_lines(scaled)
    for copy_index in range(1, factor):
        for line in copy.deepcopy(lines):
            line["id"] = f"{line.get('id', '')}_{copy_index}"
            line["start_frame"] += copy_index
            line["end_frame"] += copy_index
            scaled["subtitles"]["lines"].append(line)
    for copy_index in range(1, factor):
        for broll in copy.deepcopy(scaled.get("brolls") or []):
            broll["id"] = f"{broll.get('id', '')}_{copy_index}"
            broll["start_frame"] += copy_index
            broll["end_frame"] += copy_index
            scaled["brolls"].append(broll)
    return scaled
