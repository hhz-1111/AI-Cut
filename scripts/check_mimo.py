"""冒烟测试：确认 MiMo 的 key 能用、能看图。

跑法：
    $env:MIMO_API_KEY = "sk-..."
    .venv\\Scripts\\python.exe scripts\\check_mimo.py

只发 3 张图，花不了几分钱。**通不过就别往下跑标注**（141 段会白烧额度）。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from mimo_vision import MimoError, describe_image  # noqa: E402

FRAMES = ROOT / ".scratch" / "probe_frames"
PROMPT = (
    "这三张图是同一段口播视频里不同时刻的画面。"
    "请判断每一张：画面里的人是不是**正在对着镜头讲话**（口播），"
    "还是别的画面（如产品演示、空镜素材、文字卡）。"
    "逐张回答，每张一行，格式：第N张 = 口播/非口播，理由一句话。"
)


def main() -> int:
    files = sorted(FRAMES.glob("*.jpg"))
    if not files:
        print(f"没有测试帧，先抽几张：{FRAMES}")
        return 1

    print(f"发 {len(files)} 张图给 MiMo ...")
    try:
        answer = describe_image(files[0].read_bytes(), PROMPT)
    except MimoError as exc:
        print(f"\n失败：{exc}")
        return 1

    print("\nMiMo 回答：")
    print(answer)
    print("\n✅ key 能用，接口通")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
