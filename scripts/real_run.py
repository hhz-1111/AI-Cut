"""真片子跑一遍：把片子交给后端，出片，再把画面量出来。

不是 pytest 用例，是"这条链路在真素材上到底行不行"的实测脚本。
跑法：
    # 先另开窗口起服务
    .venv\\Scripts\\python.exe -m uvicorn server.api:create_app --factory --port 8125 --app-dir apps
    .venv\\Scripts\\python.exe scripts\\real_run.py http://127.0.0.1:8125

它做四件事：
  1. 建工程（源片 1566 帧，成片从第 630 帧起 = 模式 A 的第 21.0 秒）
  2. 出片
  3. 把成片下回来，量画面确认空镜真的落在指定帧区间、字幕在不在
  4. 报告耗时、文件大小、以及"哪些设置暂时没生效"的提醒

**为什么用饱和度判断空镜**：空镜素材是从同一条片子里截的、再整个染成青绿色，
所以它比原画面鲜艳得多。跟"某个具体颜色"比阈值容易翻车（真实画面啥颜色都有），
跟"原画面的鲜艳程度"比就稳。
"""

import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "tests"))

from golden.pixel import read_frame  # noqa: E402
from server.infra.media import probe  # noqa: E402

FPS = 30
SKIP_FRAMES = 630          # 模式 A：成片从第 21.0 秒起
OUT_FRAMES = 900           # 成片 30 秒
BROLL = (300, 390)         # 空镜落点（成片时间轴上）
CANVAS = (720, 1280)
LIBRARY = ROOT / "workspace" / "library"
WORK = ROOT / ".scratch" / "real_run"


def main(base_url: str) -> int:
    info = probe(LIBRARY / "ast_base_001.mp4")
    print(f"源片：{info.video.resolution} {float(info.fps)}fps "
          f"{info.frame_count} 帧 / {info.duration_sec:.2f} 秒")

    client = httpx.Client(base_url=base_url, timeout=900)
    body = _render(client, subtitles=True)

    print("出片中……")
    _report(body)
    return _verify(client, body)


def _render(client: httpx.Client, subtitles: bool) -> dict:
    project = client.post("/api/projects", json={
        "title": "真片子试跑" + ("（对照：关字幕）" if not subtitles else ""),
        "timeline": _timeline(subtitles),
    }).json()
    print(f"工程：{project['id']}（第 {project['version']} 版）")

    response = client.post(f"/api/projects/{project['id']}/render")
    if response.status_code != 200:
        raise SystemExit(f"出片失败（HTTP {response.status_code}）：{response.json().get('detail')}")
    return {"project_id": project["id"], **response.json()}


def _timeline(subtitles: bool = True) -> dict:
    return {
        "schema_version": "2.0",
        "project_id": "会被接口对齐掉",
        "fps": str(FPS),
        "duration_frames": OUT_FRAMES,
        "canvas": {"w": CANVAS[0], "h": CANVAS[1], "bg": "#000000"},
        "base": {"asset_id": "ast_base_001", "in_frame": SKIP_FRAMES,
                 "out_frame": SKIP_FRAMES + OUT_FRAMES},
        "brolls": [{
            "id": "br_001", "start_frame": BROLL[0], "end_frame": BROLL[1],
            "asset": {"asset_id": "ast_broll_778"}, "fit": {"mode": "cover_crop"},
        }],
        "subtitles": {"enabled": subtitles, "lines": [
            {"id": "sub_001", "start_frame": 0, "end_frame": 180,
             "text": "今天这个价格真的很划算"},
        ]},
        "audio_tracks": [],
    }


def _report(body: dict) -> None:
    print()
    print(f"成片    {body['filename']}  {body['canvas']['w']}x{body['canvas']['h']}  "
          f"{body['frames']} 帧  {body['size_bytes'] / 1024 / 1024:.1f} MB")
    print(f"渲染用时 {body['elapsed_sec']} 秒")
    print(f"落盘    {body['output']}")
    print("提醒    " + ("；".join(body["warnings"]) if body["warnings"] else "无"))


def _verify(client: httpx.Client, body: dict) -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    got = WORK / "got.mp4"
    got.write_bytes(client.get(f"/api/projects/{body['project_id']}/output").content)
    print(f"下回来  {got.stat().st_size / 1024 / 1024:.1f} MB")

    print()
    print("逐帧对比（成片的帧 vs 空镜素材自己的帧）：")
    problems = _check_broll_pixels(got, LIBRARY / "ast_broll_778.mp4")
    problems += _check_subtitles(client, got)

    print()
    if problems:
        for item in problems:
            print(f"  ✗ {item}")
        return 1
    print("✅ 真片子上跑通了：空镜落点精确、字幕确实是我烧的、成片能读")
    return 0


def _check_subtitles(client: httpx.Client, got: Path) -> list[str]:
    """证明白字是**我们烧的**，不是原片里本来就有的。

    这条原片的画面里本身就有字（「大妈背」那种），光看「有白字」说明不了什么。
    所以再渲一遍**关掉字幕**的对照片，比第 30 帧：有字幕的那份必须不一样。
    """
    print()
    print("字幕对照（原片画面里本来就有字，所以必须跟「关字幕」的版本比）：")
    plain = _render(client, subtitles=False)
    plain_path = WORK / "got_no_sub.mp4"
    plain_path.write_bytes(client.get(f"/api/projects/{plain['project_id']}/output").content)
    print(f"  对照片已渲：{plain['project_id']}，用时 {plain['elapsed_sec']} 秒")

    changed = _changed_pixels(got, plain_path)
    print(f"  第 30 帧有 {changed} 个像素不一样")

    if changed < 500:
        return [f"关掉字幕后画面几乎没变（只差 {changed} 个像素）—— 说明那些白字是原片里的"]
    print("  ✓ 关掉字幕后画面明显变了，白字确实是我们烧上去的")
    return []


def _changed_pixels(left: Path, right: Path, frame: int = 30,
                    tolerance: int = 30) -> int:
    """两段成片在第 frame 帧有多少个像素不一样。"""
    one = read_frame(left, frame, CANVAS)
    two = read_frame(right, frame, CANVAS)
    if not one or not two or len(one) != len(two):
        return -1

    count = 0
    for offset in range(0, len(one) - 2, 3):
        if any(abs(one[offset + i] - two[offset + i]) > tolerance for i in range(3)):
            count += 1
    return count


def _center(output: Path, frame: int, size: tuple[int, int]) -> tuple[int, int, int]:
    """整帧正中间那个像素。画面同一段时，这个值应该几乎一样。"""
    raw = read_frame(output, frame, size)
    if not raw:
        return (-1, -1, -1)

    width, _ = size
    offset = ((len(raw) // 2) // (width * 3)) * width * 3 + (width // 2) * 3
    return (raw[offset], raw[offset + 1], raw[offset + 2])


def _differs(left: tuple[int, int, int], right: tuple[int, int, int], tolerance: int = 40) -> bool:
    return any(abs(left[i] - right[i]) > tolerance for i in range(3))


def _check_broll_pixels(got: Path, material: Path) -> list[str]:
    """拿成片的帧和素材自己的帧比 —— 这是最硬的证据：画面真的就是那段素材。

    光看"颜色像不像"不靠谱：这条原片本身颜色就杂，空镜染色后反而不如它鲜艳。
    """
    problems: list[str] = []

    # 素材从它的第 0 帧开始播，所以成片第 BROLL[0]+k 帧对应素材第 k 帧
    inside = [(BROLL[0], 0), (BROLL[0] + 45, 45), (BROLL[1] - 1, 89)]
    for frame, material_frame in inside:
        target = _center(material, material_frame, CANVAS)
        actual = _center(got, frame, CANVAS)
        same = not _differs(target, actual)
        mark = "✓" if same else "✗"
        print(f"  {mark} 成片第 {frame:4d} 帧 == 素材第 {material_frame:3d} 帧   "
              f"成片{actual} 素材{target}")
        if not same:
            problems.append(f"第 {frame} 帧不是空镜素材")

    outside = [(BROLL[0] - 1, "前一帧"), (BROLL[1], "后一帧")]
    for frame, label in outside:
        actual = _center(got, frame, CANVAS)
        target = _center(material, 0 if frame < BROLL[0] else 89, CANVAS)
        differ = _differs(target, actual)
        mark = "✓" if differ else "✗"
        print(f"  {mark} 成片第 {frame:4d} 帧（空镜{label}）不是素材   {actual}")
        if not differ:
            problems.append(f"第 {frame} 帧该是原画面，却还是空镜")

    return problems


def _check_subtitle(output: Path) -> list[str]:
    """字幕是白字：找画面里最亮的那个像素。

    不用 golden.pixel 的 subtitle_pixel —— 它判的是"这个颜色对不对"
    （为品红那种特征色写的），而白字在真实画面里到处都是。这里只要
    "有没有很白的字"，所以直接找最亮的。
    """
    print()
    raw = read_frame(output, 30, CANVAS)
    if not raw:
        return ["第 30 帧读不出来"]

    brightest = (0, 0, 0)
    for offset in range(0, len(raw) - 2, 3):
        pixel = (raw[offset], raw[offset + 1], raw[offset + 2])
        if sum(pixel) > sum(brightest):
            brightest = pixel

    print(f"画面最亮的像素：{brightest}（第 30 帧，字幕是白字）")
    if min(brightest) < 200:
        return [f"没找到白字，最亮的只有 {brightest} —— 字幕可能没烧上去"]
    print("  ✓ 字幕烧上去了")
    return []


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8125"))
