"""逐镜头分类缓存：同镜头不重复调模型，源片换了自动失效，并发不写坏。"""

import json
import os
import threading
import time

from server.domain.video import KIND_ACTION, KIND_TALKING, Shot
from server.domain.video.brolls import ShotVerdict
from server.infra.video.classify_cache import CachedShotClassifier

EVIDENCE = {"person": True, "facing_camera": False, "mouth_moving": False,
            "body_moving": True, "demo_scene": True, "talk_to_camera": False,
            "full_body": True, "watermark": False}


def verdict(kind: str = KIND_ACTION, scene: str = "在跑步") -> ShotVerdict:
    return ShotVerdict(kind=kind, scene=scene, reason="理由",
                       evidence=dict(EVIDENCE))


def classifier_of(answer: ShotVerdict):
    calls = []

    def inner(video, shot, fps):
        calls.append((shot.start_frame, shot.end_frame))
        return answer

    inner.calls = calls
    return inner


def test_同镜头第二次命中缓存(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    inner = classifier_of(verdict())
    cached = CachedShotClassifier(inner, tmp_path / "cache.json")
    shot = Shot(start_frame=10, end_frame=20)

    first = cached(video, shot, 30)
    second = cached(video, shot, 30)

    assert first == second == verdict()
    assert len(inner.calls) == 1


def test_缓存回来仍带完整证据(tmp_path):
    """证据要跟着缓存回来：回来只剩 kind 的话，规则就退化成老的一刀切。"""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    cached = CachedShotClassifier(classifier_of(verdict()), tmp_path / "cache.json")

    back = cached(video, Shot(start_frame=0, end_frame=10), 30)

    assert back.evidence == EVIDENCE
    assert back.reason == "理由"


def test_不同镜头各算各的(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    inner = classifier_of(verdict())
    cached = CachedShotClassifier(inner, tmp_path / "cache.json")

    cached(video, Shot(start_frame=0, end_frame=10), 30)
    cached(video, Shot(start_frame=10, end_frame=20), 30)

    assert len(inner.calls) == 2


def _bump_mtime(path, delta_ns=1_000_000) -> None:
    """把修改时间往后推 1 毫秒。

    缓存按 (mtime_ns, size) 判断文件变没变；同一毫秒里覆写等长内容时这两样都一样，
    缓存会假命中 —— 这个用例在全量跑的时候偶发挂过（单独跑却过，最难查的那种）。
    """
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + delta_ns))


def test_源片内容换了缓存失效(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    inner = classifier_of(verdict(KIND_TALKING, "第一版"))
    cached = CachedShotClassifier(inner, tmp_path / "cache.json")
    shot = Shot(start_frame=0, end_frame=10)
    cached(video, shot, 30)

    video.write_bytes(b"video-b")
    _bump_mtime(video)
    cached(video, shot, 30)

    assert len(inner.calls) == 2


def test_换提示词版本缓存失效(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    inner = classifier_of(verdict(KIND_TALKING, "在讲课"))
    path = tmp_path / "cache.json"
    shot = Shot(start_frame=0, end_frame=10)
    CachedShotClassifier(inner, path, prompt_version="1")(video, shot, 30)
    CachedShotClassifier(inner, path, prompt_version="2")(video, shot, 30)

    assert len(inner.calls) == 2


def test_旧版缓存条目当未命中(tmp_path):
    """旧条目只有 [kind, scene]；不能硬读成"证据为空"塞回去。"""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    path = tmp_path / "cache.json"
    CachedShotClassifier(classifier_of(verdict()), path)(video, Shot(0, 10), 30)
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key in payload["items"]:
        payload["items"][key] = payload["items"][key][:2]
    path.write_text(json.dumps(payload), encoding="utf-8")

    inner = classifier_of(verdict(KIND_TALKING, "重算的"))
    again = CachedShotClassifier(inner, path)

    back = again(video, Shot(0, 10), 30)

    assert back.scene == "重算的"
    assert len(inner.calls) == 1


def test_旧证据字段不齐的条目当未命中(tmp_path):
    """2026-11-22 加了 talk_to_camera/full_body：六字段旧证据不能套新规则，重问。"""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    path = tmp_path / "cache.json"
    CachedShotClassifier(classifier_of(verdict()), path)(video, Shot(0, 10), 30)
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key in payload["items"]:
        evidence = payload["items"][key][3]
        evidence.pop("talk_to_camera")
        evidence.pop("full_body")
    path.write_text(json.dumps(payload), encoding="utf-8")

    inner = classifier_of(verdict(KIND_TALKING, "重算的"))
    back = CachedShotClassifier(inner, path)(video, Shot(0, 10), 30)

    assert back.scene == "重算的"
    assert len(inner.calls) == 1


def run_concurrently(jobs: list) -> list:
    """把一堆活同时放出去，等它们都跑完再收结果。"""
    results: list = [None] * len(jobs)

    def run(index: int) -> None:
        results[index] = jobs[index]()

    threads = [threading.Thread(target=run, args=(index,)) for index in range(len(jobs))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    return results


def test_同一个镜头并发只问一次模型(tmp_path):
    """检测是 4 路并发判镜头的；同一个镜头被同时问到，不能花好几份钱。"""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")
    calls: list[int] = []
    guard = threading.Lock()

    def inner(video_path, shot, fps):
        with guard:
            calls.append(shot.start_frame)
        time.sleep(0.05)      # 拖一下，保证别的线程确实撞在同一时刻
        return verdict()

    path = tmp_path / "cache.json"
    cached = CachedShotClassifier(inner, path)
    shot = Shot(start_frame=0, end_frame=10)
    results = run_concurrently([lambda: cached(video, shot, 30) for _ in range(20)])

    assert calls == [0], "20 个线程同时问，只该真调一次模型"
    assert results == [verdict()] * 20
    assert len(json.loads(path.read_text(encoding="utf-8"))["items"]) == 1


def test_并发写缓存文件不会写坏(tmp_path):
    """不同镜头并发落盘：文件要还能按 JSON 读回来，条目一个不少。"""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video-a")

    def inner(video_path, shot, fps):
        return verdict(KIND_TALKING, f"第{shot.start_frame}帧")

    path = tmp_path / "cache.json"
    cached = CachedShotClassifier(inner, path)
    shots = [Shot(start_frame=index * 10, end_frame=index * 10 + 10) for index in range(20)]
    results = run_concurrently([lambda shot=shot: cached(video, shot, 30) for shot in shots])

    items = json.loads(path.read_text(encoding="utf-8"))["items"]
    assert len(items) == 20
    assert results == [verdict(KIND_TALKING, f"第{shot.start_frame}帧") for shot in shots]
