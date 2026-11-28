"""可用字体登记表。

团队字体：
  · **特黑体**（= 思源黑体 Heavy）—— 默认，剪映里那个
  · **思源黑体**（Bold）—— 比特黑体细一档
  · **OPPO Sans 五档**（L/R/M/B/H）—— 五档字重都能选（2026-11-11 放开，之前统一用 H）

UI 下拉只列团队字体（`selectable_fonts`）；字由那批商用字体还留在登记表里，
是因为老工程的时间轴里可能存着它们，解析/出片不能因为下拉改了就不认。

**为什么要有这张表**：libass 是按字体的内部家族名找字的，不是按文件名，
也不是按"思源黑体+字重"这种组合。这些字体文件里字重信息是缺的
（OPPO Sans 五个文件的 OS/2 字重全写着 400，只靠家族名区分），
所以必须把「给用户看的名字 → libass 认的内部名」写死在这里。

**`file` 是相对 `assets/fonts` 的文件路径**：编辑器要在浏览器里预览字体，
必须拿到文件本身（`GET /api/fonts/file?label=...` 在 allowlist 里查这个路径）。
只给内部名的话前端没法加载，预览就永远跟出片不是一套字。

字体文件放在 `assets/fonts/`，由 `infra/render/fonts.py` 放进渲染工作目录（硬链接）。
"""

from dataclasses import dataclass

#: 默认字体。用户定的：以后字幕一律先用特黑体。
DEFAULT_FONT = "特黑体"

#: 剪映"特黑体"的真身。剪映只改了显示名，文件内部元数据原封未动。
TEHEI_INTERNAL = "Source Han Sans CN Heavy"

#: OPPO Sans 五档（L/R/M/B/H）。2026-11-11 起放开：以前五档统一落 H，现在选哪个渲哪个。
#: 文件里的 OS/2 字重全写 400，只能靠家族名区分，所以每个字重都显式写死。
_OPPO_WEIGHTS = (
    ("OPPO Sans L", "OPPOSans L", "OPPOSANS-L.TTF", "细"),
    ("OPPO Sans R", "OPPOSans R", "OPPOSANS-R.TTF", "常规"),
    ("OPPO Sans M", "OPPOSans M", "OPPOSANS-M.TTF", "中等"),
    ("OPPO Sans B", "OPPOSans B", "OPPOSANS-B.TTF", "粗"),
    ("OPPO Sans H", "OPPOSans H", "OPPOSANS-H.TTF", "特粗"),
)

#: 字由（HelloFont）那批商用字体，从剪映缓存里归档出来的。
#: 内部分家族名就是 "HelloFont ID <代号>"，libass 认这个。
#: ⚠️ 它们是**商用授权**字体，不是开源的，别对外分发 —— 见 assets/fonts/README.md。
#:
#: 文件名**不能照着代号推**：大字报/烈金体的文件名是 `Hellofont`（少一个 o），
#: 跟它们的内部名 `HelloFont ID ...` 不一样。所以每个都显式写死。
_HELLOFONT = (
    ("优企体", "YouQiTi", "HelloFont ID YouQiTi.ttf"),
    ("黑糖体", "HeiTang", "HelloFont ID HeiTang.ttf"),
    ("江湖体", "JiangHuTi", "HelloFont ID JiangHuTi.ttf"),
    ("皮诺曹", "Pinocchio", "HelloFont ID Pinocchio.ttf"),
    ("机械体", "JiXieTi", "HelloFont ID JiXieTi.ttf"),
    ("大字报", "DaZiBao", "Hellofont ID DaZiBao.ttf"),
    ("烈金体", "LieJinTi", "Hellofont ID LieJinTi.ttf"),
    ("墩墩体", "DunDunTi", "HelloFont ID DunDunTi.ttf"),
)

#: 特黑体 / 思源黑体的文件名。普通字体在库根，不按家族名拼（库里还有中文前缀）。
_FILE_OF_SPECIAL = {
    "特黑体": "SourceHanSansCN-Heavy.otf",
    "思源黑体": "_思源黑体SourceHanSansCN-Bold.otf",
}

#: 「思源黑体」以前在 UI 上叫「思源黑体 Bold」。老工程/老草稿里存的是老名字，
#: resolve_font 和 match_from_jianying 必须还认，不然换标签会把老片子变成系统字体。
_SIYUAN_ALIASES = ("思源黑体 Bold",)

#: 特黑体的「墨迹高 / Fontsize」锚点（56/94），也是全表的归一基准。
TEHEI_INK_RATIO = 56 / 94

#: 每个字体在 libass 里的「墨迹高 / Fontsize」系数。
#:
#: **为什么不能全库用一个锚点**：libass 的 Fontsize 是按字体自身度量（ascent+descent
#: 等）缩放的，同一个 Fontsize 出来的汉字墨迹高并不一样 —— 实测整句下 OPPO Sans
#: 五档比特黑体高 12%~17%（字重越大越高），思源黑体高 1.5%。
#: 以前全片都用「特黑体 94 → 墨迹高 56」一个锚点，换字体会让整片字幕视觉大小跳变
#: （用户报的"换字体有时变小"）。
#:
#: 数值来源（2026-11-22 实测，脚本 `.scratch/style-26/calibrate_sentence.py`）：
#: ffmpeg/libass 用**锚点原句「告别粗壮的大妈身材」**（和 56/94 那条锚点同一句话）、
#: Fontsize 200、粗体开，量墨迹框高，再按
#: `"字体墨迹高/字号" × (56/94) / ("特黑体墨迹高/字号")` 归一到特黑体锚点 ——
#: **特黑体仍是 56/94、画面一个字不变**，其它字体只做相对修正。
#: 用整句而不是单字：libass 的 Fontsize 按字体真实尺寸（ascent+descent）缩，
#: 单字（比如「国」）量出来的比例会被单个字形框带偏（OPPO 单字 +9%、整句 +16%）。
#: 换字体文件或 libass 大版本升级后要重跑脚本更新。
_INK_RATIO_OF_LABEL = {
    "特黑体": TEHEI_INK_RATIO,
    "思源黑体": 0.604981,
    "OPPO Sans L": 0.678872,
    "OPPO Sans R": 0.692726,
    "OPPO Sans M": 0.692726,
    "OPPO Sans B": 0.692726,
    "OPPO Sans H": 0.697345,
}


@dataclass(frozen=True)
class FontChoice:
    """一款可用字体：用户看到的名字 + libass 内部名 + 浏览器预览用的文件。"""

    label: str          # 用户看到的名字
    internal: str       # ASS 里 Fontname 要写的名字
    note: str = ""      # 说明，UI 上可以当提示
    #: 相对 `assets/fonts` 的文件路径；`GET /api/fonts/file` 只认登记表里这些
    file: str = ""
    #: 老名字。解析老时间轴/剪映名时一起认，但不出现在下拉里
    aliases: tuple[str, ...] = ()
    #: libass 的「墨迹高 / Fontsize」系数，见 `_INK_RATIO_OF_LABEL`。
    #: 没实测的字体（字由那批）退回特黑体锚点。
    ink_ratio: float = TEHEI_INK_RATIO


def selectable_fonts() -> list[FontChoice]:
    """团队字体。UI 下拉和字体自动识别都只在这些里面选。"""
    choices = [
        FontChoice("特黑体", TEHEI_INTERNAL, "默认，和剪映一致",
                   file=_FILE_OF_SPECIAL["特黑体"],
                   ink_ratio=_INK_RATIO_OF_LABEL["特黑体"]),
        FontChoice("思源黑体", "Source Han Sans CN Bold", "比特黑体细一档",
                   file=_FILE_OF_SPECIAL["思源黑体"],
                   aliases=_SIYUAN_ALIASES,
                   ink_ratio=_INK_RATIO_OF_LABEL["思源黑体"]),
    ]
    choices += [FontChoice(label, internal, f"OPPO Sans 字重：{note}",
                           file=filename,
                           ink_ratio=_INK_RATIO_OF_LABEL[label])
                for label, internal, filename, note in _OPPO_WEIGHTS]
    return choices


def ink_ratio_of(name: str | None) -> float:
    """字体名（label / libass 内部名 / 老别名）→「墨迹高 / Fontsize」系数。

    没登记的字体（字由那批商用字体、用户手填的名字）量不到，退回特黑体锚点 ——
    宁可和以前一样，也不瞎猜一个系数把字拉大拉小。
    """
    text = str(name or "").strip()
    if text:
        for choice in available_fonts():
            if text == choice.label or text in choice.aliases or text == choice.internal:
                return choice.ink_ratio
    return TEHEI_INK_RATIO


def available_fonts() -> list[FontChoice]:
    """登记表里的全部字体：团队字体 + 老数据里可能出现的字由字体。

    UI 列表用 `selectable_fonts()`；这个函数留给"老工程/老草稿里存的字体名
    还能不能解析"这类场景。
    """
    return selectable_fonts() + [
        FontChoice(f"字由·{label}", f"HelloFont ID {code}", "剪映云端字体，商用授权",
                   file=f"HelloFont/{filename}")
        for label, code, filename in _HELLOFONT
    ]


def font_fields(measurement: dict) -> dict:
    """量测结果里的字体结论，供“样式没量到但字体认出来了”的兜底使用。"""
    confidence = measurement.get("font_confidence")
    return {
        "font": str(measurement.get("font") or "").strip() or None,
        "font_confidence": float(confidence) if confidence is not None else None,
        "font_warning": str(measurement.get("font_warning") or ""),
    }


def resolve_font(name: str) -> str:
    """把用户给的名字翻成 libass 认的内部名。

    给内部名（比如 "Source Han Sans CN Heavy"）也直接放行 ——
    这样老的时间轴 JSON 和测试里的写法不会因为加了登记表就失效。
    """
    text = (name or "").strip()
    if not text:
        return TEHEI_INTERNAL
    for choice in available_fonts():
        if text == choice.label or text in choice.aliases:
            return choice.internal
    return text


def match_from_jianying(name: str) -> str | None:
    """把**剪映里的字体名**对上我们库里的字体，返回内部名。

    **为什么要这个**：剪映草稿里存的字体名带自己的后缀，
    比如 `特黑体-思源黑体1号`、`励字行楷简繁`。直接丢给 resolve_font
    会原样传给 libass，而 libass 找不到就悄悄用默认字体 ——
    渲染出来字体不对，还不报错。

    做法：剪映名里**包含**我们某个字体标签（或老别名）就算命中
    （`特黑体-思源黑体1号` 包含 `特黑体`）。命中多个时**按出现位置优先**
    （剪映名一般是「真名-后缀」，第一个命中的才是它真正用的字体），
    同位置再取最长名字，避免 `思源黑体` 抢走 `思源黑体 Bold`。
    """
    text = (name or "").strip()
    if not text:
        return None
    hits = [(hit, choice) for choice in available_fonts()
            if (hit := _name_hit(choice, text)) is not None]
    if not hits:
        return None
    return min(hits, key=lambda pair: pair[0])[1].internal


def _name_hit(choice: FontChoice, text: str) -> tuple[int, int] | None:
    """这个名字在剪映名里的 (最早出现位置, -最长标签长度)。没出现返回 None。"""
    names = [name for name in (choice.label,) + choice.aliases if name]
    positions = [text.find(name) for name in names if name in text]
    if not positions:
        return None
    return min(positions), -max(len(name) for name in names if name in text)
