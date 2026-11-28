"""下载人脸要用的两个模型。

跑法：.venv\\Scripts\\python.exe scripts\\fetch_models.py

为什么必须下模型：OpenCV 5 **去掉了 Haar 的 CascadeClassifier API**，
人脸检测换成了 YuNet 这个深度学习模型（几百 KB）。模型不随 pip 包发布，得单独下。

两个模型各干一件事，别搞混：
  · YuNet  —— **检测**：画面里哪块是人脸
  · SFace  —— **识别**：这张脸**是谁**（把人脸转成一串特征，比两串特征像不像）

只下一次，存到 workspace/models/，之后**检测和比对都在本地，不联网**。
"""

import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "workspace" / "models"

# 版本都固定住：上游改过输入尺寸/权重，跟旧版 OpenCV 不兼容。
# 固定版本比"永远拿最新"稳 —— 哪天上游换了，我们的结果不会突然变。
MODELS = [
    {
        "name": "face_detection_yunet_2023mar.onnx",
        "note": "检测人脸在哪",
        "url": ("https://github.com/opencv/opencv_zoo/raw/main/models/"
                "face_detection_yunet/face_detection_yunet_2023mar.onnx"),
    },
    {
        "name": "face_recognition_sface_2021dec.onnx",
        "note": "认出这张脸是谁",
        "url": ("https://github.com/opencv/opencv_zoo/raw/main/models/"
                "face_recognition_sface/face_recognition_sface_2021dec.onnx"),
    },
]

MIN_BYTES = 100_000


def main() -> int:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    failed = 0

    for model in MODELS:
        target = MODELS_DIR / model["name"]
        if target.is_file() and target.stat().st_size > MIN_BYTES:
            print(f"已经有了：{model['name']}")
            continue

        print(f"正在下载 {model['name']}（{model['note']}）...")
        try:
            _download(model["url"], target)
        except Exception as exc:  # noqa: BLE001 —— 网络问题要让用户看懂
            print(f"  下载失败：{exc}")
            failed += 1
            continue
        print(f"  完成：{target.stat().st_size // 1024} KB")

    if failed:
        print("\n没网的话，可以手动下载后放到 workspace/models/ 下。")
    return 1 if failed else 0


def _download(url: str, target: Path) -> None:
    """流式下载并报进度。

    **不要用 urlretrieve**：SFace 有 37MB，这台机器约 40KB/s，要下十几分钟，
    而它中途一个字都不打 —— 看着跟卡死一样（真这么以为过一次）。
    """
    request = urllib.request.Request(url, headers={"User-Agent": "cut-fetch-models"})
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        reported = 0

        with target.open("wb") as out:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if done - reported >= 4 * 1024 * 1024:
                    reported = done
                    size = f"/{total / 1_048_576:.1f}" if total else ""
                    print(f"    {done / 1_048_576:.1f}{size} MB", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
