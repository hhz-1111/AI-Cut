"""空镜区间的覆盖运算：并集有没有盖满、这次多盖了哪些段。

这两个纯函数被「字幕跟着区间重算」和「补行只补新盖住的画面」共用，
放一起是因为它们回答同一个问题：帧号区间之间的覆盖关系（半开区间）。
空镜是一段接一段的（158–218、218–269…），所以"盖住"要按并集算，不能只看单段。
"""


def covered_by_ranges(start_frame: int, end_frame: int,
                      ranges: list[tuple[int, int]]) -> bool:
    """[start, end) 是不是被这些区间的并集整段盖住。

    相邻两段首尾相接算盖住：一条字幕跨在接缝上时两边画面都被空镜换掉了，
    不该只因为它不在"某一个"区间里就被裁短或丢掉（用户报的"删空镜其他段字幕一起删"）。
    """
    if end_frame <= start_frame:
        return False
    cursor = start_frame
    for range_start, range_end in sorted((int(a), int(b)) for a, b in ranges):
        if range_end <= cursor:
            continue
        if range_start > cursor:
            return False
        cursor = max(cursor, range_end)
        if cursor >= end_frame:
            return True
    return False


def added_coverage(new_ranges: list[tuple[int, int]],
                   old_ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """新区间里以前没被旧空镜盖住的段 —— 补行只补这些。

    旧区间里那段缝没字幕是用户自己删的（或者早先就补过又删了），不是"这次新露出的
    画面"；再按源片文案补回来就是把用户删掉的字幕复活（审计 BUG-4）。
    """
    old = sorted((int(start), int(end)) for start, end in old_ranges)
    added: list[tuple[int, int]] = []
    for start, end in sorted((int(start), int(end)) for start, end in new_ranges):
        cursor = start
        for old_start, old_end in old:
            if old_end <= cursor or old_start >= end:
                continue
            if old_start > cursor:
                added.append((cursor, min(old_start, end)))
            cursor = max(cursor, old_end)
            if cursor >= end:
                break
        if cursor < end:
            added.append((cursor, end))
    return added
