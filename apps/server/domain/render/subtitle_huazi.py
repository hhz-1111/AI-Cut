"""把时间轴里"这一行绑了哪个花字"解析成样式对象。

和 `subtitle_animation.py` 一个套路：写成解析器交给 `subtitle_lines_of`，
而不是按"第几行对第几行"配对 —— 字幕会被重排/裁剪，按下标配对迟早错位。

规则：花字是**每一行自己选**的（和入场动画一致），所以只认 `lines[].huazi`。
写坏了（样式 id 不存在）就提醒并当"这行不加花字"，字照常按普通字幕烧。
"""

from ..subtitle import HuaziCatalog
from .rules import PlanWarning

PREFIX = "SUBTITLE_HUAZI"


def huazi_of(catalog: HuaziCatalog | None, warnings: list[PlanWarning]):
    """返回一个解析器：raw_line -> HuaziStyle | None。空表就是"不加花字"。"""
    if catalog is None or catalog.is_empty:
        if _asked(catalog):
            warnings.append(PlanWarning(
                f"{PREFIX}_MISSING",
                "花字样式表没找到（config/huazi_styles.json），这次没有花字效果"))
        return None

    seen: set[str] = set()

    def resolve(raw):
        style_id = _style_id(raw)
        if style_id is None:
            return None
        try:
            return catalog.get(style_id)
        except ValueError as exc:
            _warn_once(warnings, seen, str(exc))
            return None

    return resolve


def _style_id(raw) -> str | None:
    if not isinstance(raw, dict):
        return None
    huazi = raw.get("huazi")
    if not isinstance(huazi, dict):
        return None
    style_id = str(huazi.get("style") or "").strip()
    return style_id or None


def _asked(catalog: HuaziCatalog | None) -> bool:
    """时间轴里到底有没有要求花字（决定"样式表没找到"要不要提醒）。"""
    return catalog is not None


def _warn_once(warnings: list[PlanWarning], seen: set[str], message: str) -> None:
    if message in seen:
        return
    seen.add(message)
    warnings.append(PlanWarning(f"{PREFIX}_UNKNOWN", message))
