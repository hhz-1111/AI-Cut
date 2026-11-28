"""最终验收：把"这一轮改过的用户可见行为"用真实服务端/接口一次跑完。

为什么单独一个脚本：前面每个单项都有自己的 bench，但用户验收前需要一条
**5 分钟能复跑**的总检查，覆盖：页面可达、预览 30fps、三档代理、1080p 直通、
新建工程 30fps、非法参数拒绝。它只读 / 只临时建删一个工程，不碰用户数据。

跑法：
    .venv\\Scripts\\python.exe scripts\\bench\\final_acceptance.py
产物：workspace/reports/final_acceptance/{report.md,report.json}
"""

import copy
import json
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8000"
PROJECT_ID = "prj_eb177c7f378c"
HEVC_ASSET = "普拉提/新口播_311e0182"
H264_ASSET = "普拉提/利益点/10月17日 (1)(36)"
REPORT_DIR = pathlib.Path("workspace/reports/final_acceptance")


def request(path, method="GET", body=None, timeout=180):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode()) if raw else None
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:200]


def _range_total(asset, profile) -> int:
    url = (BASE + "/api/media/" + urllib.parse.quote(asset, safe="")
           + f"/file?profile={profile}")
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            content_range = resp.headers.get("Content-Range", "")
    except urllib.error.HTTPError:
        return 0
    try:
        return int(content_range.rsplit("/", 1)[-1])
    except (ValueError, IndexError):
        return 0


def check_page(checks):
    status = urllib.request.urlopen(BASE + "/", timeout=15).status
    checks.append(("页面可达", status == 200, f"HTTP {status}"))


def check_preview(checks):
    record = json.loads(pathlib.Path(
        f"workspace/projects/{PROJECT_ID}/project.json").read_text(encoding="utf-8"))
    timeline = record["timeline"]
    body = {"subtitles": timeline["subtitles"],
            "canvas": {"w": timeline["canvas"]["w"], "h": timeline["canvas"]["h"]},
            "fps": str(timeline["fps"]), "playhead_sec": 19.0}
    status, payload = request("/api/subtitles/preview.ass?quality=540", "POST", body)
    effects = (payload or {}).get("effects") or []
    anim = (effects[0].get("anim") if effects else {}) or {}
    checks.append(("预览接口可达", status == 200, f"HTTP {status}"))
    checks.append(("预览动画 30fps", anim.get("fps") == 30.0, f"fps={anim.get('fps')}"))
    checks.append(("预览时间按工程 fps",
                   abs(float(anim.get("start_sec") or 0) - 18.76) <= 0.01,
                   f"start={anim.get('start_sec')}"))
    bad, _ = request("/api/subtitles/preview.ass?quality=999", "POST", body)
    checks.append(("非法画质被拒绝", bad == 422, f"HTTP {bad}"))
    check_preview_cache_freshness(checks, body)


def _effects_of(payload):
    return json.dumps((payload or {}).get("effects"), ensure_ascii=False, sort_keys=True)


def check_preview_cache_freshness(checks, body):
    """预览查询缓存默认开后，改行文字/切画质必须立刻看到新结果（不能返回陈旧缓存）。"""
    status, first = request("/api/subtitles/preview.ass?quality=540", "POST", body)
    original = _effects_of(first)
    changed = copy.deepcopy(body)
    changed["subtitles"]["lines"][1]["text"] += "改"
    _, second = request("/api/subtitles/preview.ass?quality=540", "POST", changed)
    checks.append(("改字幕行后预览失效", status == 200 and _effects_of(second) != original,
                   f"status={status}"))
    _, third = request("/api/subtitles/preview.ass?quality=540", "POST", body)
    checks.append(("改回后结果一致", _effects_of(third) == original,
                   f"status={status}"))
    _, high = request("/api/subtitles/preview.ass?quality=720", "POST", body)
    checks.append(("切画质后特效重建", _effects_of(high) != original, "540→720"))


def check_proxy_tiers(checks):
    sizes = {profile: _range_total(HEVC_ASSET, profile)
             for profile in ("540p", "720p", "1080p")}
    checks.append(("三档代理可达", all(size > 0 for size in sizes.values()),
                   json.dumps(sizes)))
    checks.append(("540p < 720p < 1080p",
                   sizes["540p"] < sizes["720p"] <= sizes["1080p"],
                   json.dumps(sizes)))


def check_direct_pass(checks):
    source = pathlib.Path("workspace/library") / f"{H264_ASSET}.mp4"
    total = _range_total(H264_ASSET, "1080p")
    checks.append(("1080p 可播源直通原文件", total == source.stat().st_size,
                   f"proxy={total} source={source.stat().st_size}"))


def check_new_project_default_fps(checks):
    empty = {"schema_version": "2.0", "project_id": "", "fps": "30",
             "duration_frames": 0, "canvas": {"w": 1080, "h": 1920, "bg": "#000000"},
             "base": {}, "brolls": [], "subtitles": {"enabled": False, "lines": []},
             "audio_tracks": [], "image_overlays": []}
    status, detail = request("/api/projects", "POST",
                             {"title": "tmp_final_acceptance", "timeline": empty})
    pid = (detail or {}).get("id")
    checks.append(("可新建工程", status == 201 and bool(pid), f"HTTP {status}"))
    if not pid:
        return
    try:
        status, timeline = request(f"/api/projects/{pid}/source",
                                   "POST", {"asset_id": HEVC_ASSET})
        status = status or 0
        fps = str((timeline or {}).get("fps"))
        frames = int((timeline or {}).get("duration_frames") or 0)
        checks.append(("新工程默认 30fps", status == 200 and fps == "30", f"fps={fps}"))
        checks.append(("25fps 源换算工程帧", frames == 1734, f"frames={frames}"))
    finally:
        request(f"/api/projects/{pid}", "DELETE")


def main():
    checks = []
    check_page(checks)
    check_preview(checks)
    check_proxy_tiers(checks)
    check_direct_pass(checks)
    check_new_project_default_fps(checks)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    rows = [{"name": name, "pass": bool(ok), "detail": detail}
            for name, ok, detail in checks]
    failed = [row for row in rows if not row["pass"]]
    (REPORT_DIR / "report.json").write_text(
        json.dumps({"passed": len(rows) - len(failed), "total": len(rows),
                    "checks": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 最终验收", ""]
    lines += [f"- {'PASS' if row['pass'] else 'FAIL'}  {row['name']}：{row['detail']}"
              for row in rows]
    (REPORT_DIR / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for row in rows:
        print(("PASS" if row["pass"] else "FAIL"), row["name"], "|", row["detail"])
    print(f"\n{len(rows) - len(failed)}/{len(rows)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
