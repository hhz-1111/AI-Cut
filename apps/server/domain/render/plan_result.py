"""转换的产出：施工单 + 路径表 + 没生效的设置提醒。

单独一个文件，因为它是"转换的结果"这个概念的完整定义，
而 plan_from_timeline.py 管的是"怎么转换"。两件事。

提醒一定要活着交到调用方手里：用户调了转场、调了取景微调，
发现没生效却没人告诉他，那比直接报错还糟。
"""

from dataclasses import dataclass, field

from .models import RenderPlan
from .rules import PlanWarning


@dataclass
class PlanResult:
    plan: RenderPlan
    asset_paths: dict[str, str] = field(default_factory=dict)
    warnings: list[PlanWarning] = field(default_factory=list)

    def warning_text(self) -> str:
        return plan_warning_text(self.warnings)

    def warning_messages(self) -> list[str]:
        return [item.message for item in self.warnings]


def plan_warning_text(warnings) -> str:
    """把提醒排成给用户看的一段话。没有提醒就返回空串。"""
    if not warnings:
        return ""
    lines = [f"  · {item.message}" for item in warnings]
    return "这次导出有几处设置暂时没生效：\n" + "\n".join(lines)
