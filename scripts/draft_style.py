"""从剪映草稿直接生成一份字幕样式配置。

用法：
    .venv\\Scripts\\python.exe scripts\\draft_style.py "10月14日 (3)"
    .venv\\Scripts\\python.exe scripts\\draft_style.py "10月14日 (3)" --group 2
    .venv\\Scripts\\python.exe scripts\\draft_style.py --list "10月14日 (3)"

它干的事：
  1. 解密草稿（只读，不碰你的草稿目录）
  2. 把里面的字幕按样式分组（重点字换色会被分成不同组）
  3. 默认取条数最多的那组，换算成我们的样式参数
  4. 写进 config/styles/<草稿名>.json —— **前端可以直接读写这份**

**跟像素量测的区别**：这条路不需要看画面，白字压白背景也能读准。
换算的标定来源见 domain/subtitle/draft_units.py。
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.subtitle.draft_style import params_from_draft  # noqa: E402
from server.domain.subtitle.fonts import (  # noqa: E402
    available_fonts,
    match_from_jianying,
)
from server.infra.jianying import (  # noqa: E402
    DraftError,
    find_install_dir,
    read_styles,
)

#: 剪映草稿默认放这儿。换位置用 --drafts 指定。
DEFAULT_DRAFTS = Path(r"D:\JianyingPro Drafts")
OUT_DIR = ROOT / "config" / "styles"


def _load_groups(args) -> tuple[list | None, int]:
    """读草稿并分组。返回 (分组列表, 退出码)，退出码非 0 表示该直接返回。"""
    content = Path(args.drafts) / args.name / "draft_content.json"
    if not content.is_file():
        print(f"找不到草稿：{content}", file=sys.stderr)
        return None, 2
    try:
        return read_styles(content, find_install_dir(), fps=args.fps), 0
    except DraftError as exc:
        print(f"读草稿失败：{exc}", file=sys.stderr)
        return None, 1


def _our_label(style) -> tuple[str, str | None]:
    """把剪映字体名翻成我们库里的标签和内部名。"""
    internal = match_from_jianying(style.font_name)
    for choice in available_fonts():
        if choice.internal == internal:
            return choice.label, internal
    return style.font_name, internal


def _payload(args, groups, chosen, params) -> dict:
    """要写进文件的完整内容，附上来源便于追溯。"""
    style = chosen.style
    data = dict(params.to_dict())
    data["_来源"] = {
        "草稿": args.name,
        "分组": f"{args.group}/{len(groups)}",
        "字数": style.line_count,
        "画布": f"{style.canvas[0]}x{style.canvas[1]}",
        "样例": chosen.sample,
        "剪映原值": {
            "字号": style.font_size,
            "字体名": style.font_name,
            "描边_归一化": style.border_width,
            "字间距": style.letter_spacing,
            "行间距": "草稿里没有这个字段",
        },
    }
    return data


def _report(args, chosen, params, label, internal, out) -> None:
    style = chosen.style
    print(f"\n选了第 {args.group} 组（{style.line_count} 条字幕，"
          f"例：{chosen.sample[:16]}）")
    print(f"  字号（剪映刻度） {params.font_size}")
    print(f"  位置              x={params.transform_x:.4f}  y={params.transform_y:.4f}")
    print(f"  字色 / 描边色     {params.text_color} / {params.border_color}")
    print(f"  描边粗细（面板值）{params.border_width:.0f}")
    print(f"  字间距 / 缩放     {params.letter_spacing} / {params.clip_scale}")
    print(f"  阴影              距离 {params.shadow_distance} "
          f"alpha {params.shadow_alpha:.0f}")
    print(f"  字体              {label}"
          + (f"  → {internal}" if internal else "  → ⚠️ 库里没有，会回退"))
    print(f"\n已写入 {out}")


def main() -> int:
    parser = argparse.ArgumentParser(description="从剪映草稿生成字幕样式配置")
    parser.add_argument("name", help="草稿目录名，比如 “10月14日 (3)”")
    parser.add_argument("--drafts", default=str(DEFAULT_DRAFTS), help="草稿根目录")
    parser.add_argument("--group", type=int, default=1,
                        help="用第几组样式（从 1 数，默认取条数最多的那组）")
    parser.add_argument("--list", action="store_true", help="只列出样式分组，不写文件")
    parser.add_argument("--fps", type=float, default=30.0, help="草稿帧率")
    args = parser.parse_args()

    groups, code = _load_groups(args)
    if groups is None:
        return code
    _show_groups(groups)
    if args.list:
        return 0
    if not 1 <= args.group <= len(groups):
        print(f"--group 要在 1~{len(groups)} 之间", file=sys.stderr)
        return 2

    chosen = groups[args.group - 1]
    label, internal = _our_label(chosen.style)
    if internal is None:
        print(f"⚠️  字体「{chosen.style.font_name}」不在我们的字体库里，"
              f"渲染时会回退到默认字体。要么放进 assets/fonts/，"
              f"要么在前端换一个。", file=sys.stderr)

    params = params_from_draft(chosen.style, font_label=label)
    params.validate()

    out = OUT_DIR / f"{args.name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(_payload(args, groups, chosen, params),
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    _report(args, chosen, params, label, internal, out)
    return 0


def _show_groups(groups) -> None:
    print(f"这份草稿有 {len(groups)} 组样式：")
    for i, group in enumerate(groups, 1):
        style = group.style
        print(f"  [{i}] {style.line_count:>3} 条  字号 {style.font_size:g}  "
              f"字色 {style.text_color}  描边 {style.border_color} "
              f"宽 {style.border_width:.2f}   例：{group.sample[:16]}")


if __name__ == "__main__":
    raise SystemExit(main())
