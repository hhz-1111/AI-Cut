"""文件类响应的缓存头与条件请求（ETag / Last-Modified / 304）。

为什么自己判 If-None-Match：Starlette 的 FileResponse 只写 ETag，不处理条件请求
（`is_not_modified` 只在 StaticFiles 里用）。不在这里判，浏览器带 If-None-Match
也永远拿 200 —— 缩略图每次进页都整图回源。

缩略图用强 ETag（mtime_ns + size）：文件内容变了 ETag 必变；同一张图重复请求只回 304。
"""

import email.utils
from datetime import timezone
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, Response


def conditional_file_response(request: Request, target: Path, media_type: str,
                              headers: dict) -> Response:
    """200 + ETag/Last-Modified，或条件命中时 304（不带 body）。"""
    stat = target.stat()
    etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    merged = {**headers,
              "ETag": etag,
              "Last-Modified": email.utils.formatdate(stat.st_mtime, usegmt=True)}
    if _not_modified(request, etag, stat.st_mtime):
        return Response(status_code=304, headers=merged)
    return FileResponse(target, media_type=media_type, headers=merged)


def _not_modified(request: Request, etag: str, mtime: float) -> bool:
    if_none_match = request.headers.get("if-none-match")
    if if_none_match:
        tokens = [item.strip().removeprefix("W/") for item in if_none_match.split(",")]
        return "*" in tokens or etag in tokens
    if_modified_since = request.headers.get("if-modified-since")
    if not if_modified_since:
        return False
    try:
        since = email.utils.parsedate_to_datetime(if_modified_since)
    except (TypeError, ValueError):
        return False
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    return int(mtime) <= int(since.timestamp())
