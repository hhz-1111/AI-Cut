"""Cut 后端。

分层（依赖只能从上往下）：
    api  →  domain  →  infra
api 只做校验和转发，domain 放业务逻辑，infra 放具体实现。
"""
