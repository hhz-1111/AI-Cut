"""读剪映草稿的入口。外面只 import 这里。"""

from .draft_crypto import DraftError, decrypt_bytes, decrypt_draft, find_install_dir
from .draft_reader import (
    SubtitleStyle,
    SubtitleStyleGroup,
    read_style,
    read_styles,
    styles_of,
)

__all__ = [
    "DraftError",
    "SubtitleStyle",
    "SubtitleStyleGroup",
    "decrypt_bytes",
    "decrypt_draft",
    "find_install_dir",
    "read_style",
    "read_styles",
    "styles_of",
]
