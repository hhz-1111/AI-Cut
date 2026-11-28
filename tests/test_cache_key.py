"""缓存 key 快照：helper 与各调用点原来的手写哈希必须逐字节一致。

这些字符串是缓存文件名的一部分，变了就全量 miss；所以锁死向量，改 helper 不能改字节。
"""

import hashlib

import pytest

from server.infra.project.cache_fs import cache_key


def _old_sha1(raw: str, n: int) -> str:
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:n]


def _old_sha256(raw: str, n: int | None = None) -> str:
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return digest[:n] if n else digest


@pytest.mark.parametrize("raw", ["", "abc", "第1句压测内容", "a|b|c", "{}", "src_001@abc123"])
def test_sha1_前缀长度与手写一致(raw):
    assert cache_key(raw, digest_len=16) == _old_sha1(raw, 16)
    assert cache_key(raw, digest_len=12) == _old_sha1(raw, 12)
    assert cache_key(raw, digest_len=40) == _old_sha1(raw, 40)


@pytest.mark.parametrize("raw", ["", "abc", "第1句", "src_001"])
def test_sha256_全长与手写一致(raw):
    assert cache_key(raw, digest_len=None, algo="sha256") == _old_sha256(raw)
    assert cache_key(raw, digest_len=24, algo="sha256") == _old_sha256(raw, 24)
    assert cache_key(raw, digest_len=32, algo="sha256") == _old_sha256(raw, 32)


def test_多段用竖线连接与调用点一致():
    parts = ["a", "b", "c"]
    assert cache_key(*parts) == _old_sha1("|".join(parts), 16)
    assert cache_key("|".join(sorted(parts)), digest_len=12) == _old_sha1("a|b|c", 12)


def test_非字符串参数按文本转换():
    assert cache_key(1, 2.5) == _old_sha1("1|2.5", 16)
