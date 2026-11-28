"""接口层。外面只 import 这里。"""

from .app import create_app

__all__ = ["create_app"]
