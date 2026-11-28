"""验证一条判据：**主播是在"对着镜头讲话"还是在"做动作演示"**。

用户 2026-09-23 纠正过的关键点（原话）：
> "视频里的空镜，**有可能会有主播教学做动作的空镜**，你这个就不准确了。"

所以不能判"画面里有没有主播"（做动作的也是主播），要判**他在做什么**。

从片子第 0 帧开始，逐镜头问 AI。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\classify_shots.py          # 全部
    .venv\\Scripts\\python.exe scripts\\classify_shots.py v01      # 单条

输出 workspace/shot_classes.json（逐镜头：讲话 / 做动作 / 其他 + 画面描述 + 理由）。
"""

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "scripts"))

from mimo_vision import MimoError, describe_image  # noqa: E402
from server.infra.media import find_ffmpeg  # noqa: E402

MANIFEST = ROOT / "workspace" / "samples.json"
SHOTS = ROOT / "workspace" / "shots.json"
FRAMES = ROOT / ".scratch" / "class_frames"
OUT = ROOT / "workspace" / "shot_classes.json"

# 每个镜头抽几张图。首尾都要：一个镜头里可能夹着切镜
FRAME_POSITIONS = (0.1, 0.5, 0.9)

SLEEP_SEC = 0.7

PROMPT = """这是同一个视频里某个镜头的 3 张画面（按时间先后）。

判断**这个镜头属于下面哪一类**，只回一个 JSON，不要别的文字：

{"kind": "讲话" | "做动作" | "其他",
 "scene": "一句话描述画面在干什么",
 "reason": "一句话理由"}

三类的区别，**请严格按这个分**：

- **讲话** = 一个人**正对着镜头讲解/介绍**，说话是画面的主要内容。
  特征：人正面看镜头、表情和手势是"讲解"的样子、画面以他的上半身为主。
- **做动作** = 一个人在**演示动作**（健身动作、展示身材、演示用法），
  即使他也在说话，画面的重点也是**动作本身**。
  特征：身体在大幅运动、或者镜头在拍某个身体部位/器械、
  或者人是背对/侧对镜头在做动作。
- **其他** = 没有主要人物的画面：纯素材、产品特写、文字卡、多人场景、动画。

⚠️ 拿不准时，问自己：**"观众看这段是为了听他讲，还是为了看动作？"**
   为了听讲 → 讲话；为了看动作 → 做动作。
"""


def main() -> int:
    samples = {item["id"]: item for item in _load(MANIFEST)["samples"]}
    shots = _load(SHOTS)
    done = _load(OUT) if OUT.is_file() else {}
    names = [sys.argv[1]] if len(sys.argv) > 1 else sorted(samples)

    for name in names:
        _classify(name, samples[name], shots[name], done)
        OUT.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
        _report(name, done.get(name, {}))

    OUT.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
    _summary(done)
    return 0


def _classify(name: str, sample: dict, segments: list[dict], done: dict) -> None:
    rows = done.setdefault(name, {})
    video = Path(sample["work_copy"])

    for index, shot in enumerate(segments):
        if str(index) in rows:
            continue
        frames = _frames(video, shot, name, index)
        rows[str(index)] = _ask(frames)
        row = rows[str(index)]
        print(f"  {name} 第{index:2d}段 {shot['start_sec']:5.1f}s → {row['kind']:4s} "
              f"｜{row['scene'][:34]}")
        OUT.write_text(json.dumps(done, ensure_ascii=False, indent=2), encoding="utf-8")
        time.sleep(SLEEP_SEC)


def _ask(frames: list[bytes], attempts: int = 3) -> dict:
    """模型偶尔返回空正文（token 全花在思考上），必须重试。"""
    for _ in range(attempts):
        try:
            parsed = _parse(describe_image(frames, PROMPT))
        except MimoError as exc:
            print(f"    调用失败：{exc}")
            time.sleep(2)
            continue
        if parsed:
            return parsed
    return {"kind": "其他", "scene": "模型没给回答", "reason": ""}


def _parse(raw: str) -> dict | None:
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None

    if data.get("kind") not in ("讲话", "做动作", "其他"):
        return None
    return {"kind": data["kind"], "scene": str(data.get("scene", ""))[:80],
            "reason": str(data.get("reason", ""))[:80]}


def _frames(video: Path, shot: dict, name: str, index: int) -> list[bytes]:
    folder = FRAMES / name
    folder.mkdir(parents=True, exist_ok=True)
    span = shot["end_frame"] - shot["start_frame"]

    images = []
    for order, ratio in enumerate(FRAME_POSITIONS):
        target = folder / f"{index:03d}_{order}.jpg"
        if not target.is_file():
            _extract(video, shot["start_frame"] + int(span * ratio), target)
        images.append(target.read_bytes())
    return images


def _extract(video: Path, frame: int, target: Path) -> None:
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(video), "-vf", f"select=eq(n\\,{frame})",
               "-frames:v", "1", "-q:v", "4", str(target)]
    subprocess.run(command, check=True)


def _report(name: str, rows: dict) -> None:
    counts = {"讲话": 0, "做动作": 0, "其他": 0}
    for row in rows.values():
        counts[row["kind"]] += 1
    print(f"{name}：讲话 {counts['讲话']} / 做动作 {counts['做动作']} / 其他 {counts['其他']}")


def _summary(done: dict) -> None:
    total = {"讲话": 0, "做动作": 0, "其他": 0}
    for rows in done.values():
        for row in rows.values():
            total[row["kind"]] = total.get(row["kind"], 0) + 1
    print(f"\n合计：讲话 {total['讲话']} / 做动作 {total['做动作']} / 其他 {total['其他']}")
    print(f"结果写到 {OUT.relative_to(ROOT)}")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
