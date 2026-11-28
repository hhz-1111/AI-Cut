"""用多模态模型给每个镜头打标：这段是"口播"还是"空镜"。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\label_with_ai.py

这是**造标准答案**用的。有了它，才有东西去量"四路信号到底够不够用"。

为什么一段一次调用，而不是把整条片子一次问完：
  · 模型一次看几十张图会漏、会串行号
  · 一次一段，失败只影响一段，重试便宜
  · 结果能增量落盘，断了不用从头来

输出 workspace/labels_ai.json。**可以反复跑，已经打过的段会跳过。**
"""

import base64
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "scripts"))

from mimo_vision import DEFAULT_MODEL, MimoError, describe_image  # noqa: E402
from server.infra.media import find_ffmpeg  # noqa: E402

SHOTS = ROOT / "workspace" / "shots.json"
SIGNALS = ROOT / "workspace" / "signals.json"
MANIFEST = ROOT / "workspace" / "samples.json"
FRAMES = ROOT / ".scratch" / "label_frames"
OUT = ROOT / "workspace" / "labels_ai.json"

# 每段抽几张图。第一张和最后一张很重要：段落中间可能夹着切镜。
FRAME_POSITIONS = (0.1, 0.5, 0.9)

# 两次调用之间歇一下，别撞限流（平台是 100 请求/分钟）
SLEEP_SEC = 0.8

PROMPT = """这是一段短视频里的一个镜头，我抽了它的 3 张图（按时间先后）。

请判断这个镜头属于哪一类，**只回一个 JSON，不要别的文字**：

{"type": "口播" 或 "非口播", "reason": "一句话理由"}

判断标准：
- "口播" = 画面主要在展示**一个人对着镜头讲话**（主播出镜讲解、访谈、坐姿口播）
- "非口播" = 其他一切：产品/动作演示、纯素材画面、文字卡片、风景、多人场景、动画
- 拿不准时选 "非口播"（宁可让剪辑师多看一张，也不要漏掉该换的画面）
"""


def main() -> int:
    shots = _load(SHOTS)
    samples = {item["id"]: item for item in _load(MANIFEST)["samples"]}
    done = _load(OUT) if OUT.is_file() else {}
    only = sys.argv[1] if len(sys.argv) > 1 else None

    for name, segments in shots.items():
        if only and name != only:
            continue
        _label_sample(name, Path(samples[name]["work_copy"]), segments, done)

    OUT.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
    _report(done)
    return 0


def _label_sample(name: str, video: Path, segments: list[dict], done: dict) -> None:
    rows = done.setdefault(name, {})
    for index, shot in enumerate(segments):
        key = str(index)
        if key in rows:
            continue

        frames = _frames(video, shot, name, index)
        rows[key] = _ask(frames, shot)
        label = rows[key].get("type", "?")
        print(f"  {name} 第 {index:2d} 段 {shot['start_sec']:5.1f}~{shot['end_sec']:5.1f}s "
              f"→ {label}  {rows[key].get('reason', '')[:40]}")
        OUT.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
        time.sleep(SLEEP_SEC)


def _ask(frames: list[bytes], shot: dict) -> dict:
    """问一次模型。空回答就重试一次 —— flash 偶尔会把 token 花在思考上。"""
    for attempt in range(2):
        try:
            raw = describe_image(frames, PROMPT, model=DEFAULT_MODEL)
            parsed = _parse(raw)
            if parsed:
                return parsed
        except MimoError as exc:
            print(f"    第 {shot['start_sec']:.1f}s 这段调用失败：{exc}")
            time.sleep(2)
    return {"type": "非口播", "reason": "模型没给答案，按保守处理"}


def _parse(raw: str) -> dict | None:
    """从模型回答里抠出 JSON。它经常裹一层 ```json 或者带几句废话。"""
    text = raw.strip()
    if not text:
        return None

    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None

    kind = str(data.get("type", ""))
    if kind not in ("口播", "非口播"):
        return None
    return {"type": kind, "reason": str(data.get("reason", ""))[:120]}


def _frames(video: Path, shot: dict, name: str, index: int) -> list[bytes]:
    """抽这个镜头的关键帧。抽过的复用，重跑不用再抽。"""
    folder = FRAMES / name
    folder.mkdir(parents=True, exist_ok=True)
    span = shot["end_frame"] - shot["start_frame"]
    targets = [shot["start_frame"] + int(span * ratio) for ratio in FRAME_POSITIONS]

    images = []
    for order, frame in enumerate(targets):
        target = folder / f"{index:03d}_{order}.jpg"
        if not target.is_file():
            _extract(video, frame, target)
        images.append(target.read_bytes())
    return images


def _extract(video: Path, frame: int, target: Path) -> None:
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(video), "-vf", f"select=eq(n\\,{frame})",
               "-frames:v", "1", "-q:v", "4", str(target)]
    subprocess.run(command, check=True)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _report(done: dict) -> None:
    total = sum(len(rows) for rows in done.values())
    talking = sum(1 for rows in done.values() for row in rows.values()
                  if row.get("type") == "口播")
    print(f"\n共标注 {total} 段：口播 {talking} 段，非口播 {total - talking} 段")
    print(f"结果写到 {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    raise SystemExit(main())
